"""
libs/tag_line_edit.py - Widget QLineEdit hỗ trợ Autocomplete nhiều tag theo từ (token) phân cách bởi dấu phẩy.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCompleter, QLineEdit


class TagLineEdit(QLineEdit):
    """QLineEdit tự động gợi ý nhiều tag/nhóm phân cách bằng dấu phẩy."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._completer = None
        self.textEdited.connect(self._on_text_edited)

    def set_completer_tags(self, completions: list[str]):
        """Nạp danh sách gợi ý vào completer."""
        completer = QCompleter(completions, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setWidget(self)
        completer.activated.connect(self._on_completion_activated)
        self._completer = completer

    def _get_current_token_range(self):
        text = self.text()
        pos = self.cursorPosition()

        # Xác định phạm vi từ hiện tại đang gõ tại con trỏ
        start = text.rfind(",", 0, pos)
        start = 0 if start == -1 else start + 1

        end = text.find(",", pos)
        end = len(text) if end == -1 else end

        return start, end, text[start:end]

    def _on_text_edited(self, text):
        if not self._completer:
            return

        start, end, token = self._get_current_token_range()
        current_word = token.strip()

        # Chỉ lọc và bật popup gợi ý cho từ hiện tại
        if current_word:
            self._completer.setCompletionPrefix(current_word)
            popup = self._completer.popup()
            popup.setCurrentIndex(self._completer.completionModel().index(0, 0))
            self._completer.complete()
        else:
            self._completer.popup().hide()

    def _on_completion_activated(self, completion: str):
        start, end, _ = self._get_current_token_range()
        text = self.text()

        before = text[:start]
        after = text[end:]

        prefix_space = " " if (before and not before.endswith(" ") and not before.endswith(",")) else ""
        new_token = f"{prefix_space}{completion}, "

        new_text = before + new_token + after.lstrip()
        self.setText(new_text)

        # Di chuyển con trỏ ra ngay sau dấu phẩy vừa chèn
        new_pos = len(before + new_token)
        self.setCursorPosition(new_pos)
