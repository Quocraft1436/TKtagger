"""
calculator_dataset.py - Calculator for dataset balancing and trainer-specific dataset TOML export.
"""
import os
import re
import math
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QSpinBox, QMessageBox, QAbstractItemView, QCheckBox, QSizePolicy, QComboBox, QFileDialog,
)
from PySide6.QtCore import Qt, QSaveFile, QIODevice
from PySide6.QtGui import QFont, QColor

from libs.i18n import tr
from libs.settings_manager import settings
from libs.file_formats import normalize_caption_extension
from libs.dataset_config import dataset_images, build_dataset_toml


# ─── helpers ──────────────────────────────────────────────────────────────────

def _count_tagged_images(folder: str, caption_extension='.txt') -> int:
    return sum(image.with_suffix(caption_extension).is_file() for image in dataset_images(folder))


def _extract_repeat_from_name(folder_name: str):
    """'10_name' -> (10, 'name'), else (None, folder_name)"""
    m = re.match(r'^(\d+)_(.+)$', folder_name)
    return (int(m.group(1)), m.group(2)) if m else (None, folder_name)


def _scan_folders(root: str, caption_extension=".txt") -> list:
    results = []
    root = os.path.normpath(root)
    for dirpath, dirnames, _ in os.walk(root):
        from libs.backup_manager import BACKUP_DIR
        dirnames[:] = sorted(d for d in dirnames if d != BACKUP_DIR)
        count = _count_tagged_images(dirpath, caption_extension)
        if count > 0:
            name = os.path.basename(dirpath)
            existing_repeat, base_name = _extract_repeat_from_name(name)
            results.append({
                "path": dirpath,
                "name": name,
                "base_name": base_name,
                "image_count": count,
                "existing_repeat": existing_repeat,
                "rel_path": os.path.relpath(dirpath, root),
            })
    return results


# ─── dialog ───────────────────────────────────────────────────────────────────

class CalcDatasetDialog(QDialog):
    # folder-table column indexes
    COL_CHECK = 0
    COL_PATH = 1
    COL_IMAGES = 2
    COL_REPEAT = 3
    COL_EXISTING = 4

    def __init__(self, root_folder: str = None, standalone_app = True, parent=None):
        super().__init__(parent)
        self.is_standalone_app = standalone_app
        self.setMinimumSize(860, 640)
        self.resize(980, 720)
        self.root_folder = root_folder
        self._folders: list = []
        self._results: list = []
        self._updating_repeats = False
        self._build_ui()
        self.retranslate_ui()
        if root_folder:
            self._folder_edit.setText(root_folder)
            self._scan()

    # ── build UI ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(6)
        root.setContentsMargins(10, 8, 10, 8)

        # ── top bar: folder + all controls inline ──
        top = QHBoxLayout()
        top.setSpacing(6)

        self._folder_lbl = QLabel()
        top.addWidget(self._folder_lbl)
        self._folder_edit = QLineEdit()
        self._folder_edit.setReadOnly(True)
        top.addWidget(self._folder_edit, stretch=1)

        self._browse_btn = QPushButton()
        self._browse_btn.clicked.connect(self._browse_folder)
        top.addWidget(self._browse_btn)

        self._scan_btn = QPushButton()
        self._scan_btn.setStyleSheet("background:#2196F3; color:white; font-weight:bold;")
        self._scan_btn.clicked.connect(self._scan)
        top.addWidget(self._scan_btn)

        root.addLayout(top)

        # ── folder table header bar ──
        fbar = QHBoxLayout()
        fbar.setSpacing(6)
        self._status_lbl = QLabel()
        self._status_lbl.setStyleSheet("color:#aaa; font-style:italic;")
        fbar.addWidget(self._status_lbl)
        fbar.addStretch()
        self._sel_all_btn = QPushButton()
        self._sel_all_btn.clicked.connect(self._select_all_folders)
        self._desel_all_btn = QPushButton()
        self._desel_all_btn.clicked.connect(self._deselect_all_folders)
        self._reset_rep_btn = QPushButton()
        self._reset_rep_btn.setToolTip(tr("calc_reset_repeats_tip"))
        self._reset_rep_btn.clicked.connect(self._reset_repeats)
        fbar.addWidget(self._sel_all_btn)
        fbar.addWidget(self._desel_all_btn)
        fbar.addWidget(self._reset_rep_btn)
        root.addLayout(fbar)

        # ── folder table ──
        self._folder_table = QTableWidget(0, 5)
        hh = self._folder_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self._folder_table.setColumnWidth(0, 36)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in ((2, 110), (3, 90), (4, 110)):
            hh.setSectionResizeMode(col, QHeaderView.Fixed)
            self._folder_table.setColumnWidth(col, width)
        self._folder_table.setSelectionMode(QAbstractItemView.NoSelection)
        # Only the Repeats column is editable: its item opts in via Qt.ItemIsEditable.
        self._folder_table.setEditTriggers(
            QAbstractItemView.DoubleClicked
            | QAbstractItemView.SelectedClicked
            | QAbstractItemView.EditKeyPressed
        )
        self._folder_table.itemChanged.connect(self._on_repeat_item_changed)
        self._folder_table.setAlternatingRowColors(True)
        self._folder_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self._folder_table, stretch=2)

        # ── Middle ──
        middle = QHBoxLayout()

        self._batch_lbl = QLabel()
        middle.addWidget(self._batch_lbl)
        self._batch_spin = QSpinBox()
        self._batch_spin.setRange(1, 512)
        self._batch_spin.setValue(4)
        self._batch_spin.setFixedWidth(60)
        middle.addWidget(self._batch_spin)

        middle.addSpacing(8)
        self._epoch_lbl = QLabel()
        middle.addWidget(self._epoch_lbl)
        self._epoch_spin = QSpinBox()
        self._epoch_spin.setRange(1, 10000)
        self._epoch_spin.setValue(10)
        self._epoch_spin.setFixedWidth(65)
        middle.addWidget(self._epoch_spin)

        middle.addSpacing(8)
        self._ceil_cb = QCheckBox()
        self._ceil_cb.setChecked(True)
        middle.addWidget(self._ceil_cb)

        middle.addSpacing(8)
        self._calc_btn = QPushButton()
        self._calc_btn.setStyleSheet("background:#FF9800; color:white; font-weight:bold; padding:4px 14px;")
        self._calc_btn.clicked.connect(self._calculate)
        middle.addWidget(self._calc_btn)
        root.addLayout(middle)

        # ── result table header bar ──
        self._result_lbl = QLabel()
        self._result_lbl.setStyleSheet("color:#aaa; font-style:italic;")
        root.addWidget(self._result_lbl)

        # ── result table ──
        self._result_table = QTableWidget(0, 5)
        rh = self._result_table.horizontalHeader()
        rh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in [(1, 110), (2, 70), (3, 80), (4, 210)]:
            rh.setSectionResizeMode(col, QHeaderView.Fixed)
            self._result_table.setColumnWidth(col, w)
        self._result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._result_table.setAlternatingRowColors(True)
        self._result_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self._result_table, stretch=2)

        # ── summary row ──
        srow = QHBoxLayout()
        self._total_steps_lbl = QLabel()
        self._total_steps_lbl.setStyleSheet("font-size:14px; font-weight:bold; color:#4CAF50;")
        self._total_images_lbl = QLabel("")
        self._total_images_lbl.setStyleSheet("color:#aaa;")
        srow.addWidget(self._total_steps_lbl)
        srow.addSpacing(24)
        srow.addWidget(self._total_images_lbl)
        srow.addStretch()
        root.addLayout(srow)

        export_options = QHBoxLayout()
        self._format_lbl = QLabel()
        export_options.addWidget(self._format_lbl)
        self._format_combo = QComboBox()
        self._format_combo.addItem("kohya_ss / sd-scripts", "kohya")
        self._format_combo.addItem("Musubi Tuner", "musubi")
        export_options.addWidget(self._format_combo)
        self._resolution_lbl = QLabel()
        export_options.addWidget(self._resolution_lbl)
        self._resolution_spin = QSpinBox()
        self._resolution_spin.setRange(64, 8192)
        self._resolution_spin.setSingleStep(64)
        self._resolution_spin.setValue(1024)
        export_options.addWidget(self._resolution_spin)
        self._caption_lbl = QLabel()
        export_options.addWidget(self._caption_lbl)
        self._caption_combo = QComboBox()
        extensions = list(dict.fromkeys([normalize_caption_extension(settings.value('load_extension', 'txt')), 'txt', 'cap', 'caption']))
        self._caption_combo.addItems(['.' + ext for ext in extensions])
        export_options.addWidget(self._caption_combo)
        export_options.addStretch()
        root.addLayout(export_options)

        # ── bottom button bar ──
        bot = QHBoxLayout()
        bot.setSpacing(8)
        self._export_info_lbl = QLabel()
        self._export_info_lbl.setWordWrap(True)
        self._export_info_lbl.setStyleSheet("color:#888; font-size:11px;")
        bot.addWidget(self._export_info_lbl)
        bot.addStretch()

        self._cancel_btn = QPushButton()
        self._cancel_btn.setFixedWidth(80)
        self._cancel_btn.clicked.connect(self.reject)
        bot.addWidget(self._cancel_btn)

        self._export_btn = QPushButton()
        self._export_btn.setStyleSheet("background:#4CAF50; color:white; font-weight:bold;")
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export_toml)
        bot.addWidget(self._export_btn)

        root.addLayout(bot)
        self._batch_spin.valueChanged.connect(self._clear_results)
        self._epoch_spin.valueChanged.connect(self._clear_results)
        self._ceil_cb.toggled.connect(self._clear_results)
        self._caption_combo.currentIndexChanged.connect(self._caption_changed)

    # ── i18n ──────────────────────────────────────────────────────────────────

    def retranslate_ui(self):
        self.setWindowTitle(tr("calc_title"))

        # Top bar
        self._folder_lbl.setText(tr("calc_folder_label"))
        self._folder_edit.setPlaceholderText(tr("calc_folder_placeholder"))
        self._browse_btn.setText(tr("calc_browse_btn"))
        self._scan_btn.setText(tr("calc_scan_btn"))

        # Folder table
        self._status_lbl.setText(tr("calc_no_folder_scanned"))
        self._sel_all_btn.setText(tr("ldl_select_all"))
        self._desel_all_btn.setText(tr("ldl_deselect_all"))
        self._reset_rep_btn.setText(tr("calc_reset_repeats_btn"))
        self._folder_table.setHorizontalHeaderLabels([
            "",
            tr("calc_col_folder"),
            tr("calc_col_tagged_images"),
            tr("calc_col_repeats_input"),
            tr("calc_col_current_repeat"),
        ])

        # Middle controls
        self._batch_lbl.setText(tr("calc_batch_label"))
        self._epoch_lbl.setText(tr("calc_epoch_label"))
        self._ceil_cb.setText(tr("calc_ceil_steps_cb"))
        self._ceil_cb.setToolTip(tr("calc_ceil_steps_tooltip"))
        self._calc_btn.setText(tr("calc_calculate_btn"))

        # Result table
        self._result_lbl.setText(tr("calc_results_pending"))
        self._result_table.setHorizontalHeaderLabels([
            tr("calc_col_folder"),
            tr("calc_col_tagged_images"),
            tr("calc_col_share"),
            tr("calc_col_repeats"),
            tr("calc_col_total_images"),
        ])

        # Summary / bottom
        self._total_steps_lbl.setText(tr("calc_total_steps_empty"))
        self._export_info_lbl.setText(tr("calc_export_info"))
        self._format_lbl.setText(tr("calc_export_format"))
        self._resolution_lbl.setText(tr("calc_export_resolution"))
        self._caption_lbl.setText(tr("calc_export_caption"))
        self._export_btn.setText(tr("calc_export_btn"))
        self._cancel_btn.setText(tr("calc_cancel_btn"))

    # ── scanning ──────────────────────────────────────────────────────────────

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, tr("calc_browse_dialog_title"))
        if folder:
            self.root_folder = folder
            self._folder_edit.setText(folder)
            self._scan()

    def _scan(self):
        root = self._folder_edit.text().strip()
        if not root or not os.path.isdir(root):
            QMessageBox.warning(self, tr("calc_no_folder_title"), tr("calc_no_folder_msg"))
            return
        self.root_folder = root
        try:
            folders = _scan_folders(root, self._caption_combo.currentText())
        except OSError as exc:
            QMessageBox.warning(self, tr("calc_export_error"), str(exc))
            self._clear_results()
            return
        self._folders = folders
        self._populate_folder_table()
        self._clear_results()
        self._status_lbl.setText(
            tr("calc_scan_result", count=len(self._folders))
        )

    def _populate_folder_table(self):
        self._folder_table.setRowCount(0)
        self._updating_repeats = True
        try:
            for fd in self._folders:
                row = self._folder_table.rowCount()
                self._folder_table.insertRow(row)

                cb = QCheckBox()
                cb.setChecked(True)
                cb.toggled.connect(self._clear_results)
                cb.setStyleSheet("margin-left:10px;")
                self._folder_table.setCellWidget(row, self.COL_CHECK, cb)

                def _item(text, align=Qt.AlignVCenter | Qt.AlignLeft):
                    it = QTableWidgetItem(text)
                    it.setTextAlignment(align)
                    it.setFlags(Qt.ItemIsEnabled)
                    return it

                self._folder_table.setItem(row, self.COL_PATH, _item(fd["rel_path"]))
                self._folder_table.setItem(row, self.COL_IMAGES, _item(str(fd["image_count"]), Qt.AlignCenter))

                repeat_item = QTableWidgetItem("1")
                repeat_item.setTextAlignment(Qt.AlignCenter)
                repeat_item.setToolTip(tr("calc_repeat_input_tip"))
                repeat_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
                self._folder_table.setItem(row, self.COL_REPEAT, repeat_item)

                rep_text = str(fd["existing_repeat"]) if fd["existing_repeat"] is not None else "-"
                self._folder_table.setItem(row, self.COL_EXISTING, _item(rep_text, Qt.AlignCenter))
        finally:
            self._updating_repeats = False

    def _select_all_folders(self):
        for row in range(self._folder_table.rowCount()):
            cb = self._folder_table.cellWidget(row, 0)
            if cb:
                cb.setChecked(True)

    def _deselect_all_folders(self):
        for row in range(self._folder_table.rowCount()):
            cb = self._folder_table.cellWidget(row, 0)
            if cb:
                cb.setChecked(False)

    def _get_selected_indices(self):
        return [row for row in range(self._folder_table.rowCount())
                if (cb := self._folder_table.cellWidget(row, 0)) and cb.isChecked()]

    # ── calculation ───────────────────────────────────────────────────────────

    def _on_repeat_item_changed(self, item):
        """Validate one Repeats cell; a green cell means the user typed it."""
        if self._updating_repeats or item.column() != self.COL_REPEAT:
            return
        text = item.text().strip()
        valid = text.isdigit() and int(text) >= 1
        item.setBackground(QColor("#1a3d1a") if valid else QColor("#5a1a1a"))
        self._clear_results()

    def _reset_repeats(self):
        """Put every Repeats cell back to its default of 1."""
        self._updating_repeats = True
        try:
            for row in range(self._folder_table.rowCount()):
                item = self._folder_table.item(row, self.COL_REPEAT)
                if item is None:
                    continue
                item.setText("1")
                item.setBackground(QColor())
        finally:
            self._updating_repeats = False
        self._clear_results()

    def _get_repeats(self, indices):
        """Read one independent repeat per folder; never pooled or rescaled."""
        repeats = []
        for idx in indices:
            item = self._folder_table.item(idx, self.COL_REPEAT)
            text = item.text().strip() if item is not None else ""
            if not text.isdigit() or int(text) < 1:
                raise ValueError(tr("calc_repeat_invalid", value=text or "-"))
            repeats.append(int(text))
        return repeats

    def _calculate(self):
        sel = self._get_selected_indices()
        if not sel:
            QMessageBox.warning(self, tr("calc_no_selection_title"), tr("calc_no_selection_msg"))
            return

        try:
            repeats = self._get_repeats(sel)
        except ValueError as e:
            QMessageBox.critical(self, tr("calc_invalid_repeat_title"), str(e))
            return

        batch     = self._batch_spin.value()
        epochs    = self._epoch_spin.value()
        use_ceil  = self._ceil_cb.isChecked()

        self._results = []
        total_weighted = 0
        for i, idx in enumerate(sel):
            fd  = self._folders[idx]
            rep = repeats[i]
            tot = rep * fd["image_count"]
            total_weighted += tot
            self._results.append({
                "folder_idx": idx,
                "path":        fd["path"],
                "base_name":   fd["base_name"],
                "image_count": fd["image_count"],
                "repeat":      rep,
                "total_img":   tot,
            })

        if use_ceil:
            total_steps    = math.ceil(total_weighted / batch) * epochs
            rounding_label = f"ceil({total_weighted}/{batch})"
        else:
            total_steps    = (total_weighted // batch) * epochs
            rounding_label = f"floor({total_weighted}/{batch})"

        # populate result table
        self._result_table.setRowCount(0)
        for r in self._results:
            row = self._result_table.rowCount()
            self._result_table.insertRow(row)
            share = (r["total_img"] / total_weighted * 100) if total_weighted else 0.0
            cells = [
                (self._folders[r["folder_idx"]]["rel_path"], Qt.AlignLeft | Qt.AlignVCenter),
                (str(r["image_count"]),  Qt.AlignCenter),
                (f"{share:.1f}%",        Qt.AlignCenter),
                (str(r["repeat"]),       Qt.AlignCenter),
                (f"{r['repeat']} x {r['image_count']} = {r['total_img']}", Qt.AlignCenter),
            ]
            for col, (text, align) in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setTextAlignment(align)
                it.setFlags(Qt.ItemIsEnabled)
                self._result_table.setItem(row, col, it)
            # highlight Repeats cell
            rep_it = self._result_table.item(row, 3)
            rep_it.setBackground(QColor("#1a3d1a"))
            rep_it.setForeground(QColor("#4CAF50"))
            rep_it.setFont(QFont("", -1, QFont.Bold))

        self._result_lbl.setText(
            tr("calc_results_summary",
               count=len(self._results),
               rounding=rounding_label,
               epochs=epochs)
        )
        self._result_lbl.setStyleSheet("color:#ccc;")
        self._total_steps_lbl.setText(tr("calc_total_steps", steps=f"{total_steps:,}"))
        self._total_images_lbl.setText(
            tr("calc_weighted_summary",
               weighted=f"{total_weighted:,}",
               batch=batch,
               epochs=epochs)
        )
        self._export_btn.setEnabled(True)

    def _clear_results(self):
        self._results = []
        self._result_table.setRowCount(0)
        self._total_steps_lbl.setText(tr("calc_total_steps_empty"))
        self._total_images_lbl.setText("")
        self._result_lbl.setText(tr("calc_results_pending"))
        self._result_lbl.setStyleSheet("color:#aaa; font-style:italic;")
        self._export_btn.setEnabled(False)

    def _caption_changed(self):
        self._clear_results()
        if self.root_folder:
            self._scan()

    def _export_toml(self):
        if not self._results:
            return
        try:
            content = build_dataset_toml(
                self._results, self._format_combo.currentData(),
                self._resolution_spin.value(), self._batch_spin.value(),
                self._caption_combo.currentText())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("calc_export_error"), str(exc))
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, tr("calc_export_btn"), "dataset.toml", "TOML (*.toml)")
        if not filename:
            return
        if not filename.lower().endswith('.toml'):
            filename += '.toml'
        output = QSaveFile(filename)
        if not output.open(QIODevice.WriteOnly):
            QMessageBox.warning(self, tr("calc_export_error"), output.errorString())
            return
        data = content.encode('utf-8')
        if output.write(data) != len(data):
            error = output.errorString()
            output.cancelWriting()
            QMessageBox.warning(self, tr("calc_export_error"), error)
            return
        if not output.commit():
            QMessageBox.warning(self, tr("calc_export_error"), output.errorString())
            return
        QMessageBox.information(self, tr("save_success"), tr("calc_export_saved", path=filename))
