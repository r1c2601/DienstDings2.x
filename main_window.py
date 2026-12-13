from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import APP_VERSION, get_default_backup_dir
from core_v2 import StempeldingsV2Kernel
from database import DatabaseRepository
from sound_util import play_scan_sound
from ui_handover_v2 import HandoverModuleWidget
from ui_v2_modules import FleetAndMatrixWidget


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.repo = DatabaseRepository()
        self._run_startup_v2_db_check()
        self.repo.run_tiered_background_backup("system")

        self.resize(1380, 860)
        self.setWindowTitle(f"{self.repo.get_app_title()} ({APP_VERSION})")

        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QHBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setFixedWidth(235)
        sidebar.setStyleSheet("background-color: #F1F5F9; border-right: 1px solid #E2E8F0;")
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 18, 14, 14)
        sb_layout.setSpacing(6)

        brand = QLabel(f"{self.repo.get_app_title()} {APP_VERSION}")
        brand.setStyleSheet("font-size: 16px; font-weight: 700; color: #1E3A8A; padding: 6px;")
        sb_layout.addWidget(brand)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_daily_page())
        self.handover_widget = HandoverModuleWidget(app_title=self.repo.get_app_title())
        self.stack.addWidget(self.handover_widget)
        self.fleet_widget = FleetAndMatrixWidget()
        self.stack.addWidget(self.fleet_widget)

        for label, idx in [
            ("Tageserfassung", 0),
            ("Ausgabe / Rücknahme", 1),
            ("Fuhrpark & Matrix (v2.0)", 2),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, i=idx: self.stack.setCurrentIndex(i))
            sb_layout.addWidget(btn)

        sb_layout.addStretch()
        main_layout.addWidget(sidebar)
        main_layout.addWidget(self.stack, 1)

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
        box.setWindowTitle("Datenbank-Aktualisierung für v2.0")
        box.setText(
            "Für den Start mit dem erweiterten Schema stehen Datenbank-Anpassungen an:\n\n"
            f"• {status.get('summary')}\n\n"
            "Empfohlen: Zuerst ein Backup anlegen und danach migrieren."
        )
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

    def _build_daily_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Tageserfassung (QR-Scan & 30s-Sperre)")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(title)
        self.daily_date = QDateEdit(QDate.currentDate())
        self.daily_date.setCalendarPopup(True)
        top.addWidget(self.daily_date)
        top.addStretch()
        layout.addLayout(top)

        self.qr_scan_input = QLineEdit()
        self.qr_scan_input.setPlaceholderText("Personalnummer / QR-Code scannen (Enter)...")
        self.qr_scan_input.returnPressed.connect(self._on_scan)
        layout.addWidget(self.qr_scan_input)

        self.scan_status = QLabel("Scanner bereit.")
        layout.addWidget(self.scan_status)
        layout.addStretch()
        return page

    def _on_scan(self) -> None:
        raw = self.qr_scan_input.text().strip()
        self.qr_scan_input.clear()
        if not raw:
            return
        status, msg = self.repo.scan_clock_toggle(raw, work_date=self.daily_date.date().toString("yyyy-MM-dd"))
        play_scan_sound(status)
        self.scan_status.setText(msg)
