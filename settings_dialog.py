"""
settings_dialog.py - Preferences/Settings dialog for TKtagger
Cập nhật: Đã bọc tr() toàn bộ UI tab Models và các thông báo trạng thái.
"""

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPainter, QPalette
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from libs.app_paths import resource_path
from libs.file_formats import SUPPORTED_FORMATS, normalize_caption_extension
from libs.huggingfacedl import HFDownloaderWorker
from libs.i18n import get_dynamic_lang, tr
from libs.settings_manager import settings
from libs.shortcut_manager import PORTABLE, SHORTCUT_ACTIONS, ShortcutManager


class SettingsDialog(QDialog):
    """Settings/Preferences dialog for TKtagger"""

    def __init__(self, parent=None, main_window=None):
        super().__init__(parent)
        self.main_window = main_window
        self.settings = settings
        self.shortcut_manager = (
            getattr(main_window, "shortcut_manager", None) or ShortcutManager()
        )
        self._download_worker: HFDownloaderWorker = None
        self._is_paused = False

        self.setWindowTitle(tr("settings_title"))
        self.setGeometry(100, 100, 760, 750)

        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Initialize UI with tabs"""
        layout = QVBoxLayout()

        tabs = QTabWidget()

        self.general_tab = self._create_general_tab()
        general_scroll = QScrollArea()
        general_scroll.setWidgetResizable(True)
        general_scroll.setWidget(self.general_tab)
        tabs.addTab(general_scroll, tr("settings_tab_general"))

        self.history_tab = self._create_history_tab()
        tabs.addTab(self.history_tab, tr("settings_tab_history"))

        self.shortcuts_tab = self._create_shortcuts_tab()
        tabs.addTab(self.shortcuts_tab, tr("settings_tab_shortcuts"))

        self.workspace_tab = self._create_workspace_tab()
        tabs.addTab(self.workspace_tab, tr("settings_tab_workspace"))

        self.models_tab = self._create_models_tab()
        tabs.addTab(self.models_tab, tr("settings_tab_models"))

        layout.addWidget(tabs)

        # Bottom Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        ok_btn = QPushButton(tr("ldl_confirm"))
        ok_btn.clicked.connect(self._on_ok)

        cancel_btn = QPushButton(tr("ldl_cancel"))
        cancel_btn.clicked.connect(self.reject)

        apply_btn = QPushButton(tr("settings_apply"))
        apply_btn.clicked.connect(self._on_apply)

        btn_layout.addWidget(ok_btn)
        btn_layout.addWidget(apply_btn)
        btn_layout.addWidget(cancel_btn)

        layout.addLayout(btn_layout)
        self.setLayout(layout)

    def _create_models_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        # ── 1. Khu vực Tải Model ─────────────────────────────────────────────
        download_group = QGroupBox(tr("waifu_model_settings"))
        download_layout = QVBoxLayout(download_group)

        # HF Token input row
        token_row = QHBoxLayout()
        token_lbl = QLabel(tr("settings_hf_token_label"))
        self.hf_token_input = QLineEdit()
        self.hf_token_input.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.hf_token_input.setPlaceholderText(tr("settings_hf_token_ph"))
        token_row.addWidget(token_lbl)
        token_row.addWidget(self.hf_token_input, 1)
        download_layout.addLayout(token_row)

        # Repo ID input row
        repo_row = QHBoxLayout()
        repo_lbl = QLabel(tr("waifu_repo_id"))
        self.model_repo_input = QLineEdit()
        self.model_repo_input.setPlaceholderText(
            "SmilingWolf/wd-v1-4-convnextv2-tagger-v2"
        )
        repo_row.addWidget(repo_lbl)
        repo_row.addWidget(self.model_repo_input, 1)
        download_layout.addLayout(repo_row)

        # Progress bar
        self.download_progress_bar = QProgressBar()
        self.download_progress_bar.setRange(0, 100)
        self.download_progress_bar.setValue(0)
        self.download_progress_bar.setTextVisible(True)
        download_layout.addWidget(self.download_progress_bar)

        # Action Control Buttons Row (Tải xuống / Tạm dừng / Hủy)
        btn_row = QHBoxLayout()

        self.download_model_btn = QPushButton(tr("settings_download_model_btn"))
        self.download_model_btn.clicked.connect(self._on_download_model)

        self.pause_resume_btn = QPushButton(tr("settings_btn_pause"))
        self.pause_resume_btn.setEnabled(False)
        self.pause_resume_btn.clicked.connect(self._on_toggle_pause_resume)

        self.stop_model_btn = QPushButton(tr("settings_btn_stop"))
        self.stop_model_btn.setEnabled(False)
        self.stop_model_btn.clicked.connect(self._on_stop_download)

        btn_row.addWidget(self.download_model_btn)
        btn_row.addWidget(self.pause_resume_btn)
        btn_row.addWidget(self.stop_model_btn)
        download_layout.addLayout(btn_row)

        # Status Label
        self.download_status_label = QLabel("")
        self.download_status_label.setWordWrap(True)
        download_layout.addWidget(self.download_status_label)

        layout.addWidget(download_group)

        # ── 2. Danh sách model đã có trên máy & Nút làm mới ──────────────────
        self.models_path_label = QLabel(str(resource_path("models")))
        self.models_path_label.setWordWrap(True)
        layout.addWidget(self.models_path_label)

        self.models_tree = QTreeWidget()
        self.models_tree.setColumnCount(2)
        self.models_tree.setHeaderLabels(
            [tr("settings_model_name"), tr("settings_model_size")]
        )
        self.models_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.models_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        layout.addWidget(self.models_tree)

        refresh_button = QPushButton(tr("settings_models_refresh"))
        refresh_button.clicked.connect(self._refresh_models)
        layout.addWidget(refresh_button)

        self._load_model_download_defaults()
        self._refresh_models()
        return widget

    def _load_model_download_defaults(self):
        saved_repo = self.settings.value("wd14/repo_id", "")
        saved_token = self.settings.value("wd14/hf_token", "")
        self.model_repo_input.setText(str(saved_repo or ""))
        self.hf_token_input.setText(str(saved_token or ""))

    def _on_download_model(self):
        repo_id = self.model_repo_input.text().strip()
        token = self.hf_token_input.text().strip()
        if not repo_id:
            QMessageBox.warning(self, tr("ldl_error"), tr("waifu_repo_id"))
            return

        models_dir = resource_path("models")
        model_folder_name = repo_id.rstrip("/").split("/")[-1]
        local_dir = models_dir / model_folder_name

        force_download = False
        if local_dir.exists() and any(local_dir.iterdir()) and not self._is_paused:
            confirm = QMessageBox.question(
                self,
                tr("waifu_model_settings"),
                tr("waifu_force_download"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if confirm == QMessageBox.Yes:
                force_download = True

        self.settings.set_value("wd14/repo_id", repo_id)
        self.settings.set_value("wd14/hf_token", token)

        self.download_model_btn.setEnabled(False)
        self.pause_resume_btn.setEnabled(True)
        self.pause_resume_btn.setText(tr("settings_btn_pause"))
        self.stop_model_btn.setEnabled(True)

        self._is_paused = False
        self.download_status_label.setText(
            tr("settings_downloading_model", repo=repo_id)
        )

        self._download_worker = HFDownloaderWorker(
            repo_id=repo_id,
            target_dir=models_dir,
            token=token,
            force_download=force_download,
            parent=self,
        )
        self._download_worker.progress_updated.connect(self._on_download_progress)
        self._download_worker.finished_download.connect(self._on_download_finished)
        self._download_worker.start()

    def _on_toggle_pause_resume(self):
        if self._download_worker and self._download_worker.isRunning():
            self._is_paused = True
            self._download_worker.pause()
            self.pause_resume_btn.setText(tr("settings_btn_resume"))
            self.download_status_label.setText(tr("settings_status_paused"))
        else:
            self._on_download_model()

    def _on_stop_download(self):
        if self._download_worker and self._download_worker.isRunning():
            self._download_worker.cancel()
        self._reset_download_ui()
        self.download_status_label.setText(tr("settings_status_cancelled"))

    def _on_download_progress(self, percent: int, status_msg: str):
        self.download_progress_bar.setValue(percent)
        self.download_status_label.setText(status_msg)

    def _on_download_finished(self, success: bool, message: str):
        if not self._is_paused:
            self._reset_download_ui()

        self.download_status_label.setText(message)
        if success:
            self.download_progress_bar.setValue(100)
            self._refresh_models()
            QMessageBox.information(self, tr("save_success"), message)
        elif not self._is_paused:
            QMessageBox.warning(self, tr("ldl_error"), message)

    def _reset_download_ui(self):
        self.download_model_btn.setEnabled(True)
        self.pause_resume_btn.setEnabled(False)
        self.pause_resume_btn.setText(tr("settings_btn_pause"))
        self.stop_model_btn.setEnabled(False)
        self._is_paused = False

    def _refresh_models(self):
        self.models_tree.clear()
        models_root = resource_path("models")
        if not models_root.is_dir():
            return
        for model_dir in sorted(
            path for path in models_root.iterdir() if path.is_dir()
        ):
            total_size = 0
            for path in model_dir.rglob("*"):
                try:
                    if path.is_file():
                        total_size += path.stat().st_size
                except OSError:
                    continue
            item = QTreeWidgetItem(
                [model_dir.name, self._format_model_size(total_size)]
            )
            self.models_tree.addTopLevelItem(item)

    @staticmethod
    def _format_model_size(size: int) -> str:
        value = float(size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.1f} {unit}" if unit != "B" else f"{size} B"
            value /= 1024

    def reject(self):
        if self._download_worker and self._download_worker.isRunning():
            self._download_worker.cancel()
            self._download_worker.wait()
        super().reject()

    # ── Giữ nguyên các hàm thiết lập tab khác ───────────────────────────────
    def _create_general_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout()

        lang_group = QGroupBox(tr("settings_lang_group"))
        lang_layout = QVBoxLayout()
        lang_lbl = QLabel(tr("settings_ui_lang"))
        self.lang_combo = QComboBox()

        languages = get_dynamic_lang() or {"en": "English"}
        for code, label in languages.items():
            self.lang_combo.addItem(label, code)

        lang_layout.addWidget(lang_lbl)
        lang_layout.addWidget(self.lang_combo)
        lang_group.setLayout(lang_layout)
        layout.addWidget(lang_group)

        grid_group = QGroupBox(tr("settings_grid_group"))
        grid_layout = QVBoxLayout(grid_group)
        grid_layout.addWidget(QLabel(tr("settings_grid_style")))
        self.grid_style_combo = QComboBox()
        self.grid_style_combo.addItem(tr("settings_grid_default"), "default")
        self.grid_style_combo.addItem(tr("settings_grid_masonry"), "pinterest")
        self.grid_style_combo.addItem(tr("settings_grid_id"), "id")
        grid_layout.addWidget(self.grid_style_combo)
        self.auto_columns = QCheckBox(tr("settings_grid_adaptive"))
        grid_layout.addWidget(self.auto_columns)
        grid_layout.addWidget(QLabel(tr("settings_card_height")))
        self.card_height_combo = QComboBox()
        for key, mode in (
            ("settings_card_medium", "medium"),
            ("settings_card_tall", "tall"),
            ("settings_card_full", "full"),
        ):
            self.card_height_combo.addItem(tr(key), mode)
        grid_layout.addWidget(self.card_height_combo)
        height_hint = QLabel(tr("settings_card_height_hint"))
        height_hint.setWordWrap(True)
        grid_layout.addWidget(height_hint)
        layout.addWidget(grid_group)

        ext_group = QGroupBox(tr("settings_ext_group"))
        ext_layout = QVBoxLayout()
        self.folder_lock_check = QCheckBox(tr("settings_folder_lock"))
        ext_layout.addWidget(self.folder_lock_check)
        lock_hint = QLabel(tr("settings_lock_hint"))
        lock_hint.setWordWrap(True)
        ext_layout.addWidget(lock_hint)
        ext_lbl = QLabel(tr("settings_ext_label"))
        ext_layout.addWidget(ext_lbl)

        self.ext_button_group = QButtonGroup()
        self.radio_txt = QRadioButton(tr("settings_radio_txt"))
        self.ext_button_group.addButton(self.radio_txt, 0)
        ext_layout.addWidget(self.radio_txt)

        self.radio_cap = QRadioButton(tr("settings_radio_cap"))
        self.ext_button_group.addButton(self.radio_cap, 1)
        ext_layout.addWidget(self.radio_cap)

        self.radio_custom = QRadioButton(tr("settings_radio_custom"))
        self.ext_button_group.addButton(self.radio_custom, 2)
        ext_layout.addWidget(self.radio_custom)

        custom_layout = QHBoxLayout()
        custom_layout.setContentsMargins(20, 0, 0, 0)
        self.custom_ext_input = QLineEdit()
        self.custom_ext_input.setPlaceholderText(tr("settings_custom_placeholder"))
        self.custom_ext_input.setMaximumWidth(200)
        self.custom_ext_input.setEnabled(False)
        custom_layout.addWidget(self.custom_ext_input)
        custom_layout.addStretch()
        ext_layout.addLayout(custom_layout)

        self.radio_txt.toggled.connect(lambda checked: self._on_ext_changed())
        self.radio_cap.toggled.connect(lambda checked: self._on_ext_changed())
        self.radio_custom.toggled.connect(lambda checked: self._on_ext_changed())

        info_txt = QLabel(tr("settings_ext_info"))
        info_txt.setWordWrap(True)
        info_txt.setStyleSheet("font-size: 10px; color: #666;")
        ext_layout.addSpacing(10)
        ext_layout.addWidget(info_txt)

        ext_group.setLayout(ext_layout)
        layout.addWidget(ext_group)

        layout.addStretch()
        widget.setLayout(layout)
        return widget

    def _on_ext_changed(self):
        is_custom = self.radio_custom.isChecked()
        self.custom_ext_input.setEnabled(is_custom)
        if is_custom:
            self.custom_ext_input.setFocus()

    def _create_workspace_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        hint = QLabel(tr("workspace_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.workspace_autosave = QCheckBox(tr("workspace_autosave"))
        manager = getattr(self.main_window, "workspace", None)
        self.workspace_autosave.setChecked(
            manager.autosave_enabled if manager else False
        )
        self.workspace_autosave.toggled.connect(self._workspace_toggle_autosave)
        layout.addWidget(self.workspace_autosave)
        self.workspace_buttons = {}
        for operation in ("save", "import", "export", "reset"):
            button = QPushButton(tr("workspace_" + operation))
            button.clicked.connect(
                lambda checked=False, op=operation: self._workspace_action(op)
            )
            self.workspace_buttons[operation] = button
            layout.addWidget(button)
        self.workspace_status = QLabel()
        self.workspace_status.setWordWrap(True)
        layout.addWidget(self.workspace_status)
        layout.addStretch()
        widget.setEnabled(manager is not None)
        return widget

    def _workspace_toggle_autosave(self, enabled):
        manager = getattr(self.main_window, "workspace", None)
        if manager:
            manager.set_autosave(enabled)

    def _workspace_action(self, operation):
        manager = getattr(self.main_window, "workspace", None)
        if manager is None:
            return
        try:
            if operation == "save":
                manager.save()
            elif operation == "reset":
                manager.reset()
            elif operation == "import":
                path, _ = QFileDialog.getOpenFileName(
                    self, tr("workspace_import"), "", "JSON (*.json)"
                )
                if not path:
                    return
                manager.import_file(path)
            elif operation == "export":
                path, _ = QFileDialog.getSaveFileName(
                    self, tr("workspace_export"), "workspace.json", "JSON (*.json)"
                )
                if not path:
                    return
                if not path.lower().endswith(".json"):
                    path += ".json"
                manager.export_file(path)
            self.grid_style_combo.setCurrentIndex(
                self.grid_style_combo.findData(self.main_window.image_grid.grid_style)
            )
            self.auto_columns.setChecked(
                self.main_window.image_grid.layout_mode == "adaptive"
            )
            self.card_height_combo.setCurrentIndex(
                max(
                    0,
                    self.card_height_combo.findData(
                        self.main_window.image_grid.card_height_mode
                    ),
                )
            )
            self.workspace_status.setText(tr("workspace_done"))
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, tr("settings_tab_workspace"), str(exc))

    def _create_shortcuts_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        hint = QLabel(tr("settings_shortcuts_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.shortcut_tree = QTreeWidget()
        self.shortcut_tree.setColumnCount(3)
        self.shortcut_tree.setHeaderLabels(
            [
                tr("settings_shortcut_action"),
                tr("settings_shortcut_primary"),
                tr("settings_shortcut_alternate"),
            ]
        )
        self.shortcut_tree.setRootIsDecorated(False)
        self.shortcut_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.shortcut_tree.header().setSectionResizeMode(
            1, QHeaderView.ResizeToContents
        )
        self.shortcut_tree.header().setSectionResizeMode(
            2, QHeaderView.ResizeToContents
        )
        self.shortcut_editors = {}
        for name, group, label, _ in SHORTCUT_ACTIONS:
            item = QTreeWidgetItem(self.shortcut_tree, [tr(group) + " / " + tr(label)])
            item.setToolTip(0, item.text(0))
            editors = []
            for column in (1, 2):
                editor = QKeySequenceEdit()
                editor.setClearButtonEnabled(True)
                editor.setMinimumWidth(110)
                self.shortcut_tree.setItemWidget(item, column, editor)
                editors.append(editor)
            self.shortcut_editors[name] = editors
        layout.addWidget(self.shortcut_tree)
        reset = QPushButton(tr("settings_shortcuts_reset"))
        reset.clicked.connect(
            lambda: self._set_shortcut_editors(self.shortcut_manager.defaults)
        )
        layout.addWidget(reset)
        self._set_shortcut_editors(self.shortcut_manager.bindings)
        return widget

    def _set_shortcut_editors(self, bindings):
        for name, editors in self.shortcut_editors.items():
            keys = bindings.get(name, [])
            for index, editor in enumerate(editors):
                editor.setKeySequence(
                    QKeySequence(keys[index], PORTABLE)
                    if index < len(keys)
                    else QKeySequence()
                )

    def _shortcut_values(self):
        return {
            name: [
                editor.keySequence().toString(PORTABLE)
                for editor in editors
                if not editor.keySequence().isEmpty()
            ]
            for name, editors in self.shortcut_editors.items()
        }

    def _create_history_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout()

        history_group = QGroupBox(tr("settings_history_group"))
        history_layout = QVBoxLayout()

        max_lbl = QLabel(tr("settings_max_history_lbl"))
        max_lbl.setToolTip(tr("settings_max_history_tooltip"))
        history_layout.addWidget(max_lbl)

        spinbox_layout = QHBoxLayout()
        self.history_spin = QSpinBox()
        self.history_spin.setRange(10, 1000)
        self.history_spin.setSingleStep(10)
        self.history_spin.setValue(256)

        spinbox_layout.addWidget(self.history_spin)
        spinbox_layout.addStretch()
        history_layout.addLayout(spinbox_layout)

        warning = QLabel(tr("settings_history_warning"))
        warning.setStyleSheet("color: #FF9800; font-size: 10px;")
        warning.setWordWrap(True)
        history_layout.addWidget(warning)

        history_group.setLayout(history_layout)
        layout.addWidget(history_group)

        clear_group = QGroupBox(tr("settings_clear_history_group"))
        clear_layout = QVBoxLayout()

        clear_btn = QPushButton(tr("settings_clear_history_btn"))
        clear_btn.setStyleSheet("background: #f44336; color: white;")
        clear_btn.clicked.connect(self._on_clear_history)
        clear_layout.addWidget(clear_btn)

        clear_group.setLayout(clear_layout)
        layout.addWidget(clear_group)

        layout.addStretch()
        widget.setLayout(layout)
        return widget

    def _load_settings(self):
        self.folder_lock_check.setChecked(
            self.settings.value("folder_pid_lock", False, type=bool)
        )
        style = self.settings.value("grid_style", "default")
        self.grid_style_combo.setCurrentIndex(
            max(0, self.grid_style_combo.findData(style))
        )
        mode = self.settings.value("grid_layout_mode", "classic")
        self.auto_columns.setChecked(mode == "adaptive")
        height_mode = self.settings.value("grid_card_height", "medium")
        self.card_height_combo.setCurrentIndex(
            max(0, self.card_height_combo.findData(height_mode))
        )
        current_lang = self.settings.language
        for i in range(self.lang_combo.count()):
            if self.lang_combo.itemData(i) == current_lang:
                self.lang_combo.setCurrentIndex(i)
                break

        ext_format = self.settings.value("load_extension", "txt")
        if ext_format == "cap":
            self.radio_cap.setChecked(True)
        elif ext_format == "txt":
            self.radio_txt.setChecked(True)
        else:
            self.radio_custom.setChecked(True)
            self.custom_ext_input.setText(ext_format)

        self._on_ext_changed()
        max_history = int(self.settings.value("max_history", "256"))
        self.history_spin.setValue(max_history)

    def _on_apply(self):
        if self._save_settings():
            QMessageBox.information(self, tr("save_success"), tr("settings_saved_msg"))

    def _on_ok(self):
        if self._save_settings():
            self.accept()

    def _save_settings(self):
        bindings = self._shortcut_values()
        conflict = self.shortcut_manager.conflict(bindings)
        if conflict:
            labels = {
                name: tr(group) + " / " + tr(label)
                for name, group, label, _ in SHORTCUT_ACTIONS
            }
            QMessageBox.warning(
                self,
                tr("settings_tab_shortcuts"),
                tr(
                    "settings_shortcut_conflict",
                    first=labels[conflict[0]],
                    second=labels[conflict[1]],
                ),
            )
            return False
        old_ext = self.settings.value("load_extension", "txt")

        ext_map = {
            self.radio_txt: "txt",
            self.radio_cap: "cap",
        }

        ext = next((ext for radio, ext in ext_map.items() if radio.isChecked()), None)

        if ext is None:
            ext = self.custom_ext_input.text().strip()
            if not ext:
                QMessageBox.warning(
                    self, tr("ldl_error"), tr("settings_custom_required")
                )
                return False

            if "." + ext.strip().lstrip(".").lower() in SUPPORTED_FORMATS:
                QMessageBox.critical(
                    self, tr("ldl_error"), tr("settings_image_ext_invalid")
                )
                return False

        try:
            ext = normalize_caption_extension(ext)
        except ValueError as exc:
            QMessageBox.warning(self, tr("ldl_error"), str(exc))
            return False

        enabled = self.folder_lock_check.isChecked()
        if hasattr(
            self.main_window, "set_folder_lock"
        ) and not self.main_window.set_folder_lock(enabled):
            return False
        self.settings.set_value("folder_pid_lock", enabled)
        style = self.grid_style_combo.currentData()
        self.settings.set_value("grid_style", style)
        if hasattr(self.main_window, "image_grid"):
            self.main_window.image_grid.set_grid_style(style)
        lang_code = self.lang_combo.currentData()
        if self.main_window and hasattr(self.main_window, "switch_language"):
            self.main_window.switch_language(lang_code)
        else:
            self.settings.language = lang_code
        self.settings.set_value("load_extension", ext)

        if old_ext != ext:
            QMessageBox.information(
                self, tr("settings_restart_title"), tr("settings_restart_msg")
            )

        self.settings.set_value("max_history", self.history_spin.value())
        mode = "adaptive" if self.auto_columns.isChecked() else "classic"
        self.settings.set_value("grid_layout_mode", mode)
        if self.main_window and hasattr(self.main_window, "apply_grid_layout"):
            self.main_window.apply_grid_layout(mode)
        height_mode = self.card_height_combo.currentData()
        self.settings.set_value("grid_card_height", height_mode)
        if self.main_window and hasattr(self.main_window, "image_grid"):
            self.main_window.image_grid.set_card_height_mode(height_mode)
        self.shortcut_manager.save(bindings, self.settings)
        return True

    def _on_clear_history(self):
        confirm = QMessageBox.question(
            self,
            tr("settings_clear_history_group"),
            tr("settings_clear_history_confirm"),
            QMessageBox.Yes | QMessageBox.No,
        )

        if confirm == QMessageBox.Yes:
            if self.main_window and hasattr(self.main_window, "history"):
                self.main_window.history.clear()
                self.main_window._undo_folders.clear()
                self.main_window._redo_folders.clear()
                QMessageBox.information(
                    self, tr("save_success"), tr("settings_history_cleared")
                )
            else:
                QMessageBox.warning(
                    self, tr("ldl_error"), tr("settings_history_clear_failed")
                )
