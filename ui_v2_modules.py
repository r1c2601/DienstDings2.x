from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from config import FUEL_TYPES_CONFIG


class FleetAndMatrixWidget(QWidget):
    """Kompakte v2.0-Ansicht für Fuhrpark (inkl. Treibstoffarten & AdBlue) sowie Verfügbarkeitsmatrix."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        title = QLabel("Fuhrpark, Treibstoff / AdBlue & Disposition (v2.0)")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)

        form = QFormLayout()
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

        self.buffer_spin = QSpinBox()
        self.buffer_spin.setRange(0, 120)
        self.buffer_spin.setSuffix(" Min Nachlauf vor Ausstempeln")

        form.addRow("Treibstoff-/Energieart:", self.fuel_cb)
        form.addRow("Menge:", self.qty_spin)
        form.addRow("Einheit:", self.unit_cb)
        form.addRow("Gesamtpreis Kraftstoff/Strom:", self.price_spin)
        form.addRow("AdBlue-Menge (eigene Zeile):", self.adblue_qty)
        form.addRow("AdBlue-Gesamtpreis:", self.adblue_price)
        form.addRow("Touren-Nachlaufzeit:", self.buffer_spin)
        layout.addLayout(form)

        info = QLabel("Betriebswoche: Mo 06:00 bis Mo 05:59 (F/S/N je Tag + optionales Zeitfenster). Ampel: Grün <=10, Gelb <=30, Hellrot <=45, Tiefrot >45 Min.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(info)

        self.matrix_preview = QTableWidget(0, 8)
        self.matrix_preview.setHorizontalHeaderLabels(["Mitarbeiter", "Mo (F/S/N)", "Di (F/S/N)", "Mi (F/S/N)", "Do (F/S/N)", "Fr (F/S/N)", "Sa (F/S/N)", "So (F/S/N)"])
        layout.addWidget(self.matrix_preview, 1)

        self._on_fuel_changed()

    def _on_fuel_changed(self) -> None:
        key = self.fuel_cb.currentData() or "diesel"
        spec = FUEL_TYPES_CONFIG.get(key, FUEL_TYPES_CONFIG["diesel"])
        self.unit_cb.clear()
        self.unit_cb.addItems(spec["units"])
        self.unit_cb.setCurrentText(spec["default_unit"])
