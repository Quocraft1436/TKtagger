"""
dialogs.py - all dialog window
"""

import os

from PySide6.QtCore import QCoreApplication, QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from libs.i18n import tr


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(420, 240)
        self.setModal(True)

        self.setup_ui()
        self.retranslate_ui()

    def setup_ui(self):

        main_layout = QVBoxLayout(self)
        top_layout = QHBoxLayout()

        # icon_label = QLabel()
        # pix = QPixmap("icon.png")   # path icon
        # icon_label.setPixmap(pix.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        # icon_label.setAlignment(Qt.AlignTop)

        # top_layout.addWidget(icon_label)

        # ----- info -----
        info_layout = QVBoxLayout()

        lbl_title = QLabel("TK-Tagger")
        lbl_title.setStyleSheet("font-size:20px; font-weight:bold;")
        info_layout.addWidget(lbl_title)

        self._lbl_author = QLabel()
        info_layout.addWidget(self._lbl_author)

        url = "https://github.com/Quocraft1436/TKtagger"
        lbl_link = QLabel(f'<a href="{url}">{url}</a>')
        lbl_link.setOpenExternalLinks(True)
        info_layout.addWidget(lbl_link)

        self._lbl_version = QLabel()
        info_layout.addWidget(self._lbl_version)

        self._lbl_license = QLabel()
        self._lbl_license.setStyleSheet("font-style: italic;")
        info_layout.addWidget(self._lbl_license)

        self._lbl_copy = QLabel()
        self._lbl_copy.setWordWrap(True)
        info_layout.addWidget(self._lbl_copy)

        info_layout.addStretch()

        top_layout.addLayout(info_layout)

        main_layout.addLayout(top_layout)

        # ===== button =====
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self._close_btn = QPushButton()
        self._close_btn.setFixedWidth(80)
        self._close_btn.clicked.connect(self.close)

        btn_layout.addWidget(self._close_btn)

        main_layout.addLayout(btn_layout)

    def retranslate_ui(self):
        self.setWindowTitle(tr("about_title"))
        self._lbl_author.setText(tr("about_author"))
        version = QCoreApplication.applicationVersion()
        self._lbl_version.setText(tr("about_version", version=version))
        self._lbl_license.setText(tr("about_license"))
        self._lbl_copy.setText(tr("about_copy"))
        self._close_btn.setText(tr("about_close"))


class ExportZipDialog(QDialog):
    def __init__(self, zip_path, parent=None):
        super().__init__(parent)

        self.zip_path = os.path.abspath(zip_path)
        self.drag_start_position = QPoint()

        # self.setFixedSize(380, 330)
        self.setModal(True)
        self.setAcceptDrops(True)

        self.setup_ui()
        self.retranslate_ui()

    def setup_ui(self):

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(25, 25, 25, 20)
        main_layout.setSpacing(12)

        # ===== SUCCESS TITLE =====
        self._lbl_title = QLabel()
        self._lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_title.setStyleSheet("""
            font-size: 20px;
            font-weight: 600;
        """)

        main_layout.addWidget(self._lbl_title)

        # ===== DESCRIPTION =====
        self._lbl_description = QLabel()
        self._lbl_description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_description.setWordWrap(True)

        main_layout.addWidget(self._lbl_description)

        # ===== ZIP FILE / DRAG AREA =====
        self._drop_area = QLabel()
        self._drop_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._drop_area.setWordWrap(True)
        self._drop_area.setCursor(Qt.CursorShape.OpenHandCursor)

        self._drop_area.setStyleSheet("""
            QLabel {
                border: 2px dashed palette(mid);
                border-radius: 10px;
                padding: 16px;
                background: palette(alternate-base);
                color: palette(text);
            }
            QLabel:hover {
                border-color: palette(highlight);
            }
        """)

        self._drop_area.setToolTip("Drag this file to another location")
        self._drop_area.mousePressEvent = self.drag_mouse_press
        self._drop_area.mouseMoveEvent = self.drag_mouse_move

        main_layout.addWidget(self._drop_area)

        main_layout.addStretch()

        # ===== BUTTONS =====
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self._close_btn = QPushButton()
        self._close_btn.setFixedWidth(90)
        self._close_btn.clicked.connect(self.accept)

        btn_layout.addWidget(self._close_btn)

        main_layout.addLayout(btn_layout)

    def retranslate_ui(self):

        self.setWindowTitle(tr("export_zip_title"))

        self._lbl_title.setText(tr("export_zip_success"))

        self._lbl_description.setText(tr("export_zip_description"))

        filename = os.path.basename(self.zip_path)

        self._drop_area.setText(f"📦  {filename}\n\n{tr('export_zip_drag')}")

        self._close_btn.setText(tr("about_close"))

    # ===== DRAG & DROP OUTSIDE =====

    def drag_mouse_press(self, event):

        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_position = event.position().toPoint()

    def drag_mouse_move(self, event):

        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return

        if (
            event.position().toPoint() - self.drag_start_position
        ).manhattanLength() < QApplication.startDragDistance():
            return

        if not os.path.isfile(self.zip_path):
            return

        drag = QDrag(self)
        mime_data = QMimeData()

        mime_data.setUrls([QUrl.fromLocalFile(self.zip_path)])

        drag.setMimeData(mime_data)

        drag.exec(Qt.DropAction.CopyAction)
