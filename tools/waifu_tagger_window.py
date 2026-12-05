"""
waifu_tagger_window.py - WD14 Tagger Settings Dialog (PySide6)
Restyled to match app-wide tone: dark-friendly, compact QGroupBox sections,
green primary action button consistent with resort_tag_window_operation.py
"""

import hashlib
import json
import os
import sys

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,  # Bổ sung QCompleter
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from libs.app_paths import resource_path
from libs.i18n import has_key, tr
from libs.settings_manager import settings

# Import module mới từ thư mục libs
from libs.tag_line_edit import TagLineEdit
from tools.external_tagger import (
    detect_tool_type,
    discover_tool,
    validate_external_config,
)

# Import VirtualTagEngine để giải mã tag ảo nếu có
try:
    from tools.dict_tags import VirtualTagEngine
except ImportError:
    from dict_tags import VirtualTagEngine

# ── App-wide style constants (mirror what the rest of the app uses) ──────────
_BTN_PRIMARY = (
    "QPushButton {"
    "  font-weight: bold;"
    "  background: #4CAF50;"  # same green as resort_tag process btn
    "  color: white;"
    "  border: none;"
    "  border-radius: 3px;"
    "  padding: 4px 12px;"
    "}"
    "QPushButton:hover { background: #43A047; }"
    "QPushButton:pressed { background: #388E3C; }"
    "QPushButton:disabled { background: #555; color: #888; }"
)

_BTN_SECONDARY = (
    "QPushButton {"
    "  background: transparent;"
    "  border: 1px solid #555;"
    "  border-radius: 3px;"
    "  padding: 4px 12px;"
    "}"
    "QPushButton:hover { background: #3a3a3a; }"
)

_BTN_BROWSE = (
    "QPushButton {"
    "  background: #2d2d2d;"
    "  border: 1px solid #555;"
    "  border-radius: 3px;"
    "  padding: 3px 8px;"
    "  min-width: 72px;"
    "}"
    "QPushButton:hover { background: #3a3a3a; }"
)


class MultiTagCompleter(QCompleter):
    """QCompleter hỗ trợ autocomplete theo từng tag sau dấu phẩy."""

    def __init__(self, completions, parent=None):
        super().__init__(completions, parent)
        self.setCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterMode(Qt.MatchContains)

    def pathFromIndex(self, index):
        text = self.widget().text()
        cursor_pos = self.widget().cursorPosition()
        last_comma = text.rfind(",", 0, cursor_pos)
        prefix = text[: last_comma + 1] + " " if last_comma != -1 else ""
        completion = super().pathFromIndex(index)
        return prefix + completion


class WaifuTaggerWindow(QDialog):
    tagging_started = Signal(dict)

    def __init__(
        self,
        parent=None,
        current_folder: str = None,
        root_folder: str = None,
        dict_data: dict = None,
        all_tags: list = None,
    ):
        super().__init__(parent)
        self.current_folder = current_folder or ""
        self.root_folder = root_folder or current_folder or ""
        self.dict_data = dict_data or {}
        self.all_tags = all_tags or []

        self.resize(580, 780)
        self.setup_ui()
        self.retranslate_ui()
        self._setup_completers()
        saved_type = settings.value("wd14/tool_type", "self")
        saved_path = settings.value("wd14/tool_path", str(resource_path()))
        if saved_type == "auto":
            try:
                saved_type = detect_tool_type(saved_path)
            except ValueError:
                saved_type = "self"
        if self.tool_type.findData(saved_type) < 0:
            saved_type = "self"
        self.tool_type.setCurrentIndex(max(0, self.tool_type.findData(saved_type)))
        self.tool_path.setText(saved_path)
        self.python_path.setText(
            settings.value("wd14/python_path", self._default_python())
        )
        saved_architecture = settings.value("wd14/architecture", "wd14")
        self.architecture_combo.setCurrentIndex(
            max(0, self.architecture_combo.findData(saved_architecture))
        )
        self._scan_tool()
        saved_model = settings.value("wd14/model_path", "")
        model_restored = False
        for index in range(self.model_combo.count()):
            model = self.model_combo.itemData(index)
            if model and model.get("onnx_path") == saved_model:
                self.model_combo.setCurrentIndex(index)
                model_restored = True
                break
        if saved_model and not model_restored:
            self.model_combo.setCurrentIndex(self.model_combo.count() - 1)
            self.onnx_path.setText(saved_model)
            self.csv_path.setText(settings.value("wd14/csv_path", ""))
            self.architecture_combo.setCurrentIndex(
                max(0, self.architecture_combo.findData(saved_architecture))
            )
        self._refresh_threshold_sliders()

    # ─────────────────────────────────────────────
    #  UI
    # ─────────────────────────────────────────────
    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        # ── Scrollable body ───────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(2, 2, 4, 2)
        layout.setSpacing(6)

        # ── 0. Execution Mode ─────────────────────
        self._mode_group = QGroupBox()
        v_mode = QVBoxLayout(self._mode_group)
        v_mode.setSpacing(4)

        mode_row = QHBoxLayout()
        self._run_mode_lbl = QLabel()
        mode_row.addWidget(self._run_mode_lbl)
        self.tool_type = QComboBox()
        for label, key in (
            ("Self", "self"),
            ("Kohya_ss", "kohya_ss"),
            ("ComfyUI", "comfyui"),
            ("OneTrainer", "onetrainer"),
            ("Animagine", "animagine"),
            ("sd-scripts", "sd_scripts"),
        ):
            self.tool_type.addItem(label, key)
        mode_row.addWidget(self.tool_type, 1)
        v_mode.addLayout(mode_row)

        self.tool_frame = QWidget()
        tool_layout = QGridLayout(self.tool_frame)
        tool_layout.setContentsMargins(0, 0, 0, 0)
        self._tool_path_lbl = QLabel()
        self.tool_path = QLineEdit()
        self._tool_browse_btn = QPushButton()
        self._tool_browse_btn.clicked.connect(self._browse_tool)
        tool_layout.addWidget(self._tool_path_lbl, 0, 0)
        tool_layout.addWidget(self.tool_path, 0, 1)
        tool_layout.addWidget(self._tool_browse_btn, 0, 2)
        self._python_lbl = QLabel()
        self.python_path = QLineEdit()
        self._python_browse_btn = QPushButton()
        self._python_browse_btn.clicked.connect(self._browse_python)
        tool_layout.addWidget(self._python_lbl, 1, 0)
        tool_layout.addWidget(self.python_path, 1, 1)
        tool_layout.addWidget(self._python_browse_btn, 1, 2)
        self.tool_status = QLabel()
        self.tool_status.setWordWrap(True)
        tool_layout.addWidget(self.tool_status, 2, 0, 1, 3)
        v_mode.addWidget(self.tool_frame)
        self.tool_frame.setVisible(True)
        self.tool_path.editingFinished.connect(self._scan_tool)
        self.tool_type.currentIndexChanged.connect(self._scan_tool)
        layout.addWidget(self._mode_group)

        # ── 1. Model Settings ─────────────────────
        self._model_group = QGroupBox()
        grid = QGridLayout(self._model_group)
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(6)

        self._repo_id_lbl = QLabel()
        grid.addWidget(self._repo_id_lbl, 0, 0)
        self.architecture_combo = QComboBox()
        try:
            try:
                from tools.tagger_logic import get_supported_architectures
            except ImportError:
                from tagger_logic import get_supported_architectures

            archs = get_supported_architectures()
            if not isinstance(archs, dict) or not archs:
                raise ValueError(
                    "tagger_logic không trả về danh sách kiến trúc hợp lệ."
                )

            for arch_id, arch_name in archs.items():
                self.architecture_combo.addItem(str(arch_name), arch_id)

        except Exception as exc:
            # Báo lỗi cho người dùng và hiển thị "None" trên ComboBox
            QMessageBox.warning(
                self,
                tr("waifu_win_title") if hasattr(self, "tr") else "Tagger Error",
                f"Lỗi khi truy vấn kiến trúc hỗ trợ từ tagger_logic:\n{exc}",
            )
            self.architecture_combo.clear()
            self.architecture_combo.addItem("None", None)

        grid.addWidget(self.architecture_combo, 0, 1, 1, 2)

        self.model_combo = QComboBox()
        self.model_combo.currentIndexChanged.connect(self._select_detected_model)
        grid.addWidget(self.model_combo, 1, 0, 1, 3)

        self._onnx_lbl = QLabel()
        grid.addWidget(self._onnx_lbl, 2, 0)
        self.onnx_path = QLineEdit()
        grid.addWidget(self.onnx_path, 2, 1)
        self._btn_browse_onnx = QPushButton()
        self._btn_browse_onnx.setStyleSheet(_BTN_BROWSE)
        self._btn_browse_onnx.clicked.connect(self._browse_onnx)
        grid.addWidget(self._btn_browse_onnx, 2, 2)

        self._csv_lbl = QLabel()
        grid.addWidget(self._csv_lbl, 3, 0)
        self.csv_path = QLineEdit()
        grid.addWidget(self.csv_path, 3, 1)
        self._btn_browse_csv = QPushButton()
        self._btn_browse_csv.setStyleSheet(_BTN_BROWSE)
        self._btn_browse_csv.clicked.connect(self._browse_csv)
        grid.addWidget(self._btn_browse_csv, 3, 2)
        for widget in (
            self._onnx_lbl,
            self.onnx_path,
            self._btn_browse_onnx,
            self._csv_lbl,
            self.csv_path,
            self._btn_browse_csv,
        ):
            widget.hide()

        self.force_download = QCheckBox()
        self.force_download.hide()

        layout.addWidget(self._model_group)

        # ── 3. Scope / Folder ─────────────────────
        self._scope_group = QGroupBox()
        v_scope = QVBoxLayout(self._scope_group)
        v_scope.setSpacing(4)

        scope_row = QHBoxLayout()
        self._target_folder_lbl = QLabel()
        scope_row.addWidget(self._target_folder_lbl)
        self.folder_label = QLabel(self.current_folder or "")
        self.folder_label.setStyleSheet("color: #888; font-size: 11px;")
        self.folder_label.setWordWrap(True)
        scope_row.addWidget(self.folder_label, 1)
        v_scope.addLayout(scope_row)

        self.include_subfolders = QCheckBox()
        self.include_subfolders.setChecked(False)
        v_scope.addWidget(self.include_subfolders)

        self.alpha_to_white = QCheckBox()
        self.alpha_to_white.setChecked(True)
        v_scope.addWidget(self.alpha_to_white)
        layout.addWidget(self._scope_group)

        # ── 4. Tag Processing ─────────────────────
        self._opt_group = QGroupBox()
        v_opt = QVBoxLayout(self._opt_group)
        v_opt.setSpacing(4)

        # TODO add HBox layout with Label here
        mode_layout = QHBoxLayout()
        self._write_mode_lbl = QLabel(tr("waifu_write_mode"))
        self.write_mode = QComboBox()
        self.write_mode.addItems([tr("waifu_mode_skip"), tr("waifu_mode_overwrite")])
        self.write_mode.setCurrentIndex(1)  # Mặc định là Overwrite
        mode_layout.addWidget(self._write_mode_lbl)
        mode_layout.addWidget(self.write_mode, 1)
        v_opt.addLayout(mode_layout)

        self.char_expand = QCheckBox()
        self.remove_underscore = QCheckBox()
        self.remove_underscore.setChecked(True)
        self.append_tags = QCheckBox()

        for w in [
            self.char_expand,
            self.remove_underscore,
            self.append_tags,
        ]:
            v_opt.addWidget(w)

        layout.addWidget(self._opt_group)

        # ── 5. Filters ────────────────────────────
        self._filter_group = QGroupBox()
        v_filter = QVBoxLayout(self._filter_group)
        v_filter.setSpacing(4)

        self._prefix_lbl = QLabel()
        v_filter.addWidget(self._prefix_lbl)
        self.prefix = TagLineEdit()
        v_filter.addWidget(self.prefix)

        self._undesired_lbl = QLabel()
        v_filter.addWidget(self._undesired_lbl)
        self.undesired = TagLineEdit()
        v_filter.addWidget(self.undesired)

        layout.addWidget(self._filter_group)

        # ── 6. Thresholds ─────────────────────────
        self._thresh_group = QGroupBox()
        t_grid = QGridLayout(self._thresh_group)
        t_grid.setVerticalSpacing(6)

        # Sliders are built dynamically from tagger_logic.get_model_threshold_config
        self._thresh_grid = t_grid
        # category -> {"label", "use", "last", "slider", "value"}
        self.category_threshold_widgets = {}
        self._thresh_grid.setColumnStretch(3, 1)  # slider column
        self._hdr_use = QLabel()
        self._hdr_last = QLabel()
        for hdr in (self._hdr_use, self._hdr_last):
            hdr.setAlignment(Qt.AlignCenter)
            hdr.setStyleSheet("color: #888; font-size: 11px;")
        t_grid.addWidget(self._hdr_use, 0, 1)
        t_grid.addWidget(self._hdr_last, 0, 2)
        self._threshold_state = None  # (model_key, categories) currently displayed
        self.architecture_combo.currentIndexChanged.connect(
            self._refresh_threshold_sliders
        )
        self.onnx_path.editingFinished.connect(self._refresh_threshold_sliders)
        self.csv_path.editingFinished.connect(self._refresh_threshold_sliders)
        self._refresh_threshold_sliders()

        layout.addWidget(self._thresh_group)
        layout.addStretch()

        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        # ── Bottom action bar ─────────────────────
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color: #444;")
        root.addWidget(sep)

        btn_bar = QHBoxLayout()
        btn_bar.addStretch()

        self._cancel_btn = QPushButton()
        self._cancel_btn.setStyleSheet(_BTN_SECONDARY)
        self._cancel_btn.clicked.connect(self.reject)
        btn_bar.addWidget(self._cancel_btn)

        self.btn_run = QPushButton()
        self.btn_run.setFixedHeight(34)
        self.btn_run.setStyleSheet(_BTN_PRIMARY)
        self.btn_run.clicked.connect(self._collect_and_run)
        btn_bar.addWidget(self.btn_run)

        root.addLayout(btn_bar)

    def retranslate_ui(self):
        self.setWindowTitle(tr("waifu_win_title"))

        # Execution mode
        self._mode_group.setTitle(tr("waifu_execution_environment"))
        self._run_mode_lbl.setText(tr("waifu_tool_type"))
        self._tool_path_lbl.setText(tr("waifu_tool_path"))
        self._python_lbl.setText(tr("waifu_tool_python"))
        self._tool_browse_btn.setText(tr("waifu_browse"))
        self._python_browse_btn.setText(tr("waifu_browse"))

        # Model settings
        self._model_group.setTitle(tr("waifu_model_settings"))
        self._repo_id_lbl.setText(tr("waifu_model_architecture"))
        self._onnx_lbl.setText(tr("waifu_onnx_label"))
        self.onnx_path.setPlaceholderText(tr("waifu_onnx_placeholder"))
        self._btn_browse_onnx.setText(tr("waifu_browse"))
        self._csv_lbl.setText(tr("waifu_csv_label"))
        self.csv_path.setPlaceholderText(tr("waifu_csv_placeholder"))
        self._btn_browse_csv.setText(tr("waifu_browse"))
        self.force_download.setText(tr("waifu_force_download"))

        # Scope
        self._scope_group.setTitle(tr("waifu_scope"))
        self._target_folder_lbl.setText(tr("waifu_target_folder"))
        if not self.folder_label.text():
            self.folder_label.setText(tr("waifu_no_folder"))
        self.include_subfolders.setText(tr("waifu_include_sub"))
        self.include_subfolders.setToolTip(tr("waifu_include_sub_tooltip"))
        self.alpha_to_white.setText(tr("waifu_alpha_white"))
        self.alpha_to_white.setToolTip(tr("waifu_alpha_tooltip"))

        # Tag processing
        self._opt_group.setTitle(tr("waifu_tag_processing"))
        self.char_expand.setText(tr("waifu_char_expand"))
        self.remove_underscore.setText(tr("waifu_remove_underscore"))
        self.append_tags.setText(tr("waifu_append_tags"))

        # Filters
        self._filter_group.setTitle(tr("waifu_filters"))
        self._prefix_lbl.setText(tr("waifu_prefix_label"))
        self._undesired_lbl.setText(tr("waifu_undesired_label"))

        # Thresholds
        self._thresh_group.setTitle(tr("waifu_thresholds"))
        self._hdr_use.setText(self._tr("waifu_col_use", "Use"))
        self._hdr_last.setText(self._tr("waifu_col_last", "Last"))
        for category, w in self.category_threshold_widgets.items():
            w["label"].setText(self._category_label(category))
            w["use"].setToolTip(self._tr("waifu_use_this_tag", "Use this tag"))
            w["last"].setToolTip(
                self._tr(
                    "waifu_force_last_tag",
                    "Force this tag as the last tag (off = default position)",
                )
            )

        # Buttons
        self._cancel_btn.setText(tr("ldl_cancel"))
        self.btn_run.setText(tr("waifu_run_btn"))

    # ─────────────────────────────────────────────
    #  Helpers
    # ─────────────────────────────────────────────
    def _create_slider(self, default: int = 35):
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(default)
        val_lbl = QLabel(f"{default / 100:.2f}")
        val_lbl.setFixedWidth(36)
        slider.valueChanged.connect(lambda v: val_lbl.setText(f"{v / 100:.2f}"))
        return slider, val_lbl

    @staticmethod
    def _tr(key: str, default: str) -> str:
        text = tr(key)
        return default if (not text or text == key) else text

    @staticmethod
    def _default_flags(category: str) -> tuple:
        # rating was opt-in before (checkbox unchecked); every other category was always on
        return (category != "rating", False)

    @staticmethod
    def _category_label(category: str) -> str:
        # Key động: category lạ (vd "category_7") có thể chưa có bản dịch →
        # kiểm tra trước để không in warning và giữ nhãn dễ đọc làm fallback.
        key = f"waifu_threshold_{category}"
        if not has_key(key):
            return category.replace("_", " ").title()
        return tr(key)

    def _model_threshold_key(self) -> str:
        arch = self.architecture_combo.currentData() or "wd14"
        onnx = self.onnx_path.text().strip()
        basis = os.path.realpath(onnx) if onnx else arch
        digest = hashlib.sha1(f"{arch}|{basis}".encode("utf-8")).hexdigest()[:16]
        return f"wd14/thresholds/{digest}"

    def _save_displayed_thresholds(self):
        if not self._threshold_state or not self.category_threshold_widgets:
            return
        values = {
            c: w["slider"].value() for c, w in self.category_threshold_widgets.items()
        }
        flags = {
            c: [w["use"].isChecked(), w["last"].isChecked()]
            for c, w in self.category_threshold_widgets.items()
        }
        try:
            settings.set_value(self._threshold_state[0], json.dumps(values))
            settings.set_value(self._threshold_state[0] + "_flags", json.dumps(flags))
        except Exception:
            pass

    def _load_saved_thresholds(self, key: str) -> dict:
        try:
            data = json.loads(settings.value(key, "") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _query_threshold_categories(self) -> dict:
        arch_id = self.architecture_combo.currentData() or "wd14"
        try:
            try:
                from tools.tagger_logic import get_model_threshold_config
            except ImportError:
                from tagger_logic import get_model_threshold_config
            cfg = get_model_threshold_config(
                arch_id,
                model_path=self.onnx_path.text().strip() or None,
                vocabulary_path=self.csv_path.text().strip() or None,
            )
            categories = cfg.get("categories") or {}
            if categories:
                return dict(categories)
        except Exception:
            pass
        return {"general": 35, "character": 35}  # fallback if tagger_logic fails

    def _refresh_threshold_sliders(self, *_args):
        """Rebuild sliders from tagger_logic for the selected model."""
        if not hasattr(self, "_thresh_grid"):
            return
        key = self._model_threshold_key()
        categories = self._query_threshold_categories()
        state = (key, tuple(categories.items()))
        if state == self._threshold_state:
            return

        self._save_displayed_thresholds()  # remember previous model's values

        for w in self.category_threshold_widgets.values():
            for widget in w.values():
                self._thresh_grid.removeWidget(widget)
                widget.deleteLater()
        self.category_threshold_widgets = {}

        saved = self._load_saved_thresholds(key)
        saved_flags = self._load_saved_thresholds(key + "_flags")
        # Row layout: [label category] [use] [last] [slider] value  (row 0 = headers)
        for row, (category, default) in enumerate(categories.items(), start=1):
            try:
                value = int(saved.get(category, default))
            except (TypeError, ValueError):
                value = int(default)
            slider, value_label = self._create_slider(max(0, min(100, value)))
            label = QLabel(self._category_label(category))

            use_default, last_default = self._default_flags(category)
            stored = saved_flags.get(category)
            if isinstance(stored, list) and len(stored) == 2:
                use_default, last_default = bool(stored[0]), bool(stored[1])
            use_cb = QCheckBox()
            use_cb.setChecked(use_default)
            use_cb.setToolTip(self._tr("waifu_use_this_tag", "Use this tag"))
            last_cb = QCheckBox()
            last_cb.setChecked(last_default)
            last_cb.setToolTip(
                self._tr(
                    "waifu_force_last_tag",
                    "Force this tag as the last tag (off = default position)",
                )
            )
            # "Last" only matters while the category is used
            last_cb.setEnabled(use_default)
            slider.setEnabled(use_default)
            use_cb.toggled.connect(last_cb.setEnabled)
            use_cb.toggled.connect(slider.setEnabled)

            self._thresh_grid.addWidget(label, row, 0)
            self._thresh_grid.addWidget(use_cb, row, 1, Qt.AlignCenter)
            self._thresh_grid.addWidget(last_cb, row, 2, Qt.AlignCenter)
            self._thresh_grid.addWidget(slider, row, 3)
            self._thresh_grid.addWidget(value_label, row, 4)
            self.category_threshold_widgets[category] = {
                "label": label,
                "use": use_cb,
                "last": last_cb,
                "slider": slider,
                "value": value_label,
            }
        self._threshold_state = state

    @staticmethod
    def _default_python():
        root = resource_path()
        for relative in (
            ".venv/bin/python",
            "venv/bin/python",
            ".venv/Scripts/python.exe",
            "venv/Scripts/python.exe",
        ):
            candidate = root / relative
            if candidate.is_file():
                return str(candidate)
        return sys.executable

    def _browse_tool(self):
        path = QFileDialog.getExistingDirectory(
            self, tr("waifu_tool_path"), self.tool_path.text()
        )
        if path:
            self.tool_path.setText(path)
            self.python_path.clear()
            self._scan_tool()

    def _browse_python(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("waifu_tool_python"), self.tool_path.text()
        )
        if path:
            self.python_path.setText(path)

    def _scan_tool(self):
        path = self.tool_path.text().strip()
        previous = self.model_combo.currentData()
        self.model_combo.clear()
        models = []
        error_message = ""
        models_root = resource_path("models")

        if models_root.is_dir():
            for model_dir in sorted(models_root.iterdir()):
                onnx = model_dir / "model.onnx"
                csv_file = model_dir / "selected_tags.csv"
                json_file = model_dir / "model_vocabulary.json"

                # Ưu tiên CSV, nếu không có sẽ lấy JSON
                tag_file = (
                    csv_file
                    if csv_file.is_file()
                    else (json_file if json_file.is_file() else None)
                )

                if onnx.is_file() and tag_file is not None:
                    folder_name = model_dir.name.lower()
                    if any(
                        k in folder_name for k in ("camie", "cl_tagger", "cella110n")
                    ):
                        arch = "camie_v2"
                    elif "pixai" in folder_name:
                        arch = "pixai"
                    else:
                        arch = "wd14"

                    models.append(
                        {
                            "name": model_dir.name,
                            "source": "self",
                            "architecture": arch,
                            "onnx_path": str(onnx),
                            "csv_path": str(tag_file),
                        }
                    )
        try:
            if path:
                info = discover_tool(path, self.tool_type.currentData())
                models.extend(info["models"])
                if (
                    not self.python_path.text().strip()
                    or getattr(self, "_last_tool_type", None)
                    != self.tool_type.currentData()
                ):
                    self.python_path.setText(
                        info["python_path"]
                        or (
                            self._default_python()
                            if self.tool_type.currentData() == "self"
                            else ""
                        )
                    )
                self._last_tool_type = self.tool_type.currentData()
            else:
                info = {"models": [], "python_path": ""}
        except ValueError as exc:
            info = {"models": [], "python_path": ""}
            error_message = str(exc)
        seen = set()
        for model in models:
            path_key = (
                os.path.realpath(model["onnx_path"]),
                model.get("source", self.tool_type.currentData()),
            )
            if path_key in seen:
                continue
            seen.add(path_key)
            origin = model.get("source", self.tool_type.currentData())
            origin_label = (
                tr("waifu_model_internal")
                if origin == "self"
                else {
                    "kohya_ss": "Kohya_ss",
                    "comfyui": "ComfyUI",
                    "onetrainer": "OneTrainer",
                    "animagine": "Animagine",
                    "sd_scripts": "sd-scripts",
                }.get(origin, origin)
            )
            label = f"{model['name']} ({origin_label})"
            self.model_combo.addItem(label, model)
        if previous:
            for index in range(self.model_combo.count()):
                model = self.model_combo.itemData(index)
                if model and model["onnx_path"] == previous.get("onnx_path"):
                    self.model_combo.setCurrentIndex(index)
                    break
        self.model_combo.addItem(tr("waifu_model_custom"), {"custom": True})
        if error_message:
            self.tool_status.setText(error_message)
        elif not path:
            self.tool_status.setText(tr("waifu_tool_hint"))
        else:
            self.tool_status.setText(
                tr(
                    "waifu_tool_found",
                    tool=self.tool_type.currentData(),
                    count=len(models),
                )
            )

    def _select_detected_model(self, index):
        model = self.model_combo.itemData(index)
        if model:
            is_custom = model.get("custom", False)
            for widget in (
                self._onnx_lbl,
                self.onnx_path,
                self._btn_browse_onnx,
                self._csv_lbl,
                self.csv_path,
                self._btn_browse_csv,
            ):
                widget.setVisible(is_custom)
            if is_custom:
                self.onnx_path.clear()
                self.csv_path.clear()
                self._refresh_threshold_sliders()
                return
            self.onnx_path.setText(model["onnx_path"])
            self.csv_path.setText(model["csv_path"])
            self.architecture_combo.setCurrentIndex(
                max(
                    0,
                    self.architecture_combo.findData(model.get("architecture", "wd14")),
                )
            )
            self._refresh_threshold_sliders()

    def _browse_onnx(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("waifu_browse_onnx_title"), "", tr("waifu_browse_onnx_filter")
        )
        if path:
            self.onnx_path.setText(path)
            model_dir = os.path.dirname(path)
            candidate_csv = os.path.join(model_dir, "selected_tags.csv")
            candidate_json = os.path.join(model_dir, "model_vocabulary.json")

            if not self.csv_path.text():
                if os.path.isfile(candidate_csv):
                    self.csv_path.setText(candidate_csv)
                elif os.path.isfile(candidate_json):
                    self.csv_path.setText(candidate_json)
            self._refresh_threshold_sliders()

    def _browse_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("waifu_browse_csv_title"), "", tr("waifu_browse_csv_filter")
        )
        if path:
            self.csv_path.setText(path)
            self._refresh_threshold_sliders()

    def _setup_completers(self):
        suggestions = set()

        # 1. Thêm tên nhóm dạng #GroupName
        for gname in self.dict_data.keys():
            if gname != "order" and not gname.endswith("_para"):
                suggestions.add(f"#{gname}")

        # 2. Thêm tag từ Dictionary (kể cả virtual tags)
        engine = VirtualTagEngine(self.dict_data)
        tag_map = engine.build_tag_map()
        suggestions.update(tag_map.keys())

        # 3. Thêm tag trong thư mục hiện tại
        suggestions.update(self.all_tags)

        sorted_suggestions = sorted(suggestions, key=lambda s: s.lower())

        # Gán danh sách gợi ý vào ô nhập
        self.prefix.set_completer_tags(sorted_suggestions)
        self.undesired.set_completer_tags(sorted_suggestions)

    def _expand_group_tags(self, raw_tokens: list[str]) -> list[str]:
        """Chuyển đổi các token dạng #NameGroup thành danh sách tag thực tế."""
        expanded = []
        engine = VirtualTagEngine(self.dict_data) if self.dict_data else None

        for token in raw_tokens:
            clean_token = token.strip().strip("'\"")
            if not clean_token:
                continue

            if clean_token.startswith("#"):
                group_name = clean_token[1:].strip()

                # Tìm nhóm khớp tên trong dict (không phân biệt hoa thường)
                matched_gname = None
                if self.dict_data:
                    for g in self.dict_data.keys():
                        if g.lower() == group_name.lower():
                            matched_gname = g
                            break

                if matched_gname and self.dict_data:
                    gdata = self.dict_data[matched_gname]
                    tags_raw = (
                        gdata.get("Tags", gdata.get("tags", {}))
                        if isinstance(gdata, dict)
                        else {}
                    )
                    tag_keys = (
                        list(tags_raw.keys())
                        if isinstance(tags_raw, dict)
                        else (tags_raw if isinstance(tags_raw, list) else [])
                    )

                    for t in tag_keys:
                        if engine and engine.is_virtual(t):
                            expanded.extend(engine.expand(t, matched_gname))
                        else:
                            expanded.append(t.lower().strip())
                else:
                    # Nếu không tìm thấy nhóm, giữ nguyên token sạch
                    expanded.append(clean_token)
            else:
                expanded.append(clean_token)

        # Loại bỏ trùng lặp và giữ nguyên thứ tự
        result = []
        seen = set()
        for t in expanded:
            if t not in seen:
                seen.add(t)
                result.append(t)
        return result

    # ─────────────────────────────────────────────
    #  Collect config & emit signal
    # ─────────────────────────────────────────────
    def _collect_and_run(self):
        onnx = self.onnx_path.text().strip()
        csv = self.csv_path.text().strip()
        self._refresh_threshold_sliders()

        category_thresholds = {
            c: w["slider"].value() / 100
            for c, w in self.category_threshold_widgets.items()
        }
        category_use = {
            c: w["use"].isChecked() for c, w in self.category_threshold_widgets.items()
        }
        category_last = {
            c: w["last"].isChecked() for c, w in self.category_threshold_widgets.items()
        }

        # Lấy token gốc từ ô nhập liệu
        raw_prefix = [t.strip() for t in self.prefix.text().split(",") if t.strip()]
        raw_undesired = [
            t.strip() for t in self.undesired.text().split(",") if t.strip()
        ]

        config = {
            "mode": self.tool_type.currentData(),
            "tool_path": self.tool_path.text().strip(),
            "tool_type": self.tool_type.currentData(),
            "python_path": self.python_path.text().strip(),
            "architecture": self.architecture_combo.currentData(),
            "onnx_path": onnx if onnx else None,
            "csv_path": csv if csv else None,
            "force_download": False,
            "alpha_to_white": self.alpha_to_white.isChecked(),
            "target_folder": self.current_folder,
            "root_folder": self.root_folder,
            "include_subfolders": self.include_subfolders.isChecked(),
            "write_mode": ["skip", "overwrite"][self.write_mode.currentIndex()],
            "gen_threshold": category_thresholds.get("general", 0.35),
            "char_threshold": category_thresholds.get("character", 0.35),
            "category_thresholds": category_thresholds,
            "char_expand": self.char_expand.isChecked(),
            "remove_underscore": self.remove_underscore.isChecked(),
            "append_tags": self.append_tags.isChecked(),
            "category_use": category_use,
            "category_last": category_last,
            "use_rating": category_use.get("rating", False),
            "rating_as_last": category_last.get("rating", False),
            # Tự động mở rộng #NameGroup thành danh sách tag thực tế khi chạy
            "prefix_tags": self._expand_group_tags(raw_prefix),
            "undesired_tags": self._expand_group_tags(raw_undesired),
            "replacement_map": {},
        }

        try:
            validate_external_config(config)
        except ValueError as exc:
            QMessageBox.warning(self, tr("waifu_exec_mode"), str(exc))
            return

        for key in ("tool_path", "tool_type", "python_path", "mode"):
            settings.set_value("wd14/" + key, config[key])
        settings.set_value("wd14/model_path", config["onnx_path"] or "")
        settings.set_value("wd14/csv_path", config["csv_path"] or "")
        settings.set_value("wd14/architecture", config["architecture"])
        self._save_displayed_thresholds()
        self.tagging_started.emit(config)
        self.accept()
