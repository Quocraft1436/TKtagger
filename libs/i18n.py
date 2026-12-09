"""
i18n.py - Internationalization helper for TKtagger
Loads translations dynamically from separate language JSON files in the lang/ directory.
No languages or display names are hardcoded.
"""

import json
import os
import inspect

from libs.app_paths import resource_path

_LANG: str = ""                     # Ngôn ngữ đang chọn
_DEFAULT_LANG: str = "en"           # Ngôn ngữ mặc định làm fallback (có thể tùy chỉnh)
_STRINGS: dict = {}                 # Bộ nhớ đệm cho từ điển ngôn ngữ hiện tại
_LANG_CACHE: dict = {}              # Cache dữ liệu JSON của các ngôn ngữ
_DISPLAY_NAMES_OVERRIDE: dict = {}  # Cho phép tùy chỉnh tên hiển thị ngôn ngữ từ code
_DEBUG_LANG: bool = False
_WARN_I18N: bool = True


def _lang_dir() -> str:
    """Trả về đường dẫn tới thư mục chứa các file ngôn ngữ (JSON)."""
    return str(resource_path("lang"))


def _load_language(lang: str) -> dict:
    """Tự động tải file JSON của ngôn ngữ được yêu cầu và lưu vào cache."""
    if not lang:
        return {}

    if lang in _LANG_CACHE:
        return _LANG_CACHE[lang]

    lang_file = os.path.join(_lang_dir(), f"{lang}.json")

    if not os.path.exists(lang_file):
        if _WARN_I18N:
            print(f"[warning] missing language file: {lang_file}")
        _LANG_CACHE[lang] = {}
        return {}

    try:
        with open(lang_file, encoding="utf-8") as f:
            strings = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        if _WARN_I18N:
            print(f"[warning] failed to load language file {lang_file}: {exc}")
        _LANG_CACHE[lang] = {}
        return {}

    _LANG_CACHE[lang] = strings
    return strings


def register_language_json(lang_code: str, json_data: dict):
    """
    Cho phép đăng ký/nạp dữ liệu JSON ngôn ngữ tự động trực tiếp từ code hoặc API.
    """
    code = normalize_language(lang_code)
    if code not in _LANG_CACHE:
        _LANG_CACHE[code] = {}
    _LANG_CACHE[code].update(json_data)

    if code == _LANG:
        global _STRINGS
        _STRINGS = _LANG_CACHE[code]


def set_default_language(lang: str):
    """Tùy chỉnh ngôn ngữ mặc định (fallback) mà không viết cứng trong code."""
    global _DEFAULT_LANG
    _DEFAULT_LANG = normalize_language(lang)


def set_display_name_override(lang_code: str, display_name: str):
    """Cho phép tùy chỉnh tên hiển thị của một ngôn ngữ."""
    code = normalize_language(lang_code)
    _DISPLAY_NAMES_OVERRIDE[code] = display_name


def _display_name_from(data, lang_code: str) -> str:
    """Lấy tên hiển thị từ dữ liệu JSON ("language_name" hoặc "lang"), fallback là mã."""
    if isinstance(data, dict):
        for key in ("language_name", "lang"):
            name = data.get(key)
            if isinstance(name, str) and name.strip():
                return name
    return lang_code


def get_dynamic_lang() -> dict:
    """
    Quét tự động thư mục lang/ và dữ liệu trong cache để trả về danh sách ngôn ngữ động.

    Ưu tiên lấy tên hiển thị từ:
      1. Đã set thủ công qua set_display_name_override()
      2. Trường "language_name" (hoặc "lang" kiểu cũ) trong file JSON,
         ví dụ: {"language_name": "Tiếng Việt"}
      3. Tên mã ngôn ngữ (fallback)

    Trả về dict: { "vi": "Tiếng Việt", "en": "English", ... }
    """
    dynamic_langs = {}

    # 1. Quét các file JSON trong thư mục lang/
    i18n_dir = _lang_dir()
    if os.path.isdir(i18n_dir):
        for filename in sorted(os.listdir(i18n_dir)):
            if filename.endswith(".json"):
                lang_code = os.path.splitext(filename)[0]
                data = _load_language(lang_code)
                # Lấy tên hiển thị trong JSON nếu có
                display_name = _display_name_from(data, lang_code)
                dynamic_langs[lang_code] = display_name

    # 2. Bổ sung các ngôn ngữ đã được load/register động qua memory
    for lang_code, data in _LANG_CACHE.items():
        if lang_code not in dynamic_langs:
            display_name = _display_name_from(data, lang_code)
            dynamic_langs[lang_code] = display_name

    # 3. Ghi đè tên hiển thị nếu có tùy chỉnh từ người dùng
    for lang_code, name in _DISPLAY_NAMES_OVERRIDE.items():
        dynamic_langs[lang_code] = name

    return dynamic_langs


def _get_call_location() -> str:
    """Trả về vị trí dòng code gọi hàm tr()."""
    frame = inspect.currentframe()
    try:
        frame = frame.f_back.f_back
        if frame is None:
            return "unknown location"
        filename = os.path.basename(frame.f_code.co_filename)
        line = frame.f_lineno
        return f"{filename}:{line}"
    finally:
        del frame


def check_languages():
    """Kiểm tra độ phủ giữa các file ngôn ngữ so với ngôn ngữ mặc định."""
    ref_lang = _DEFAULT_LANG
    ref_data = _load_language(ref_lang)

    if not ref_data:
        print(f"[warning] reference language file ({ref_lang}.json) is missing or empty")
        return

    i18n_dir = _lang_dir()
    if not os.path.isdir(i18n_dir):
        print(f"[warning] language directory missing: {i18n_dir}")
        return

    reference_keys = set(ref_data.keys()) - {"lang"}

    for filename in sorted(os.listdir(i18n_dir)):
        if not filename.endswith(".json"):
            continue

        lang = os.path.splitext(filename)[0]
        if lang == ref_lang:
            continue

        strings = _load_language(lang)
        language_keys = set(strings.keys()) - {"lang"}

        missing_keys = sorted(reference_keys - language_keys)
        extra_keys = sorted(language_keys - reference_keys)

        for key in missing_keys:
            print(f"[warning] language missing key Ref from {ref_lang.upper()}: {lang.upper()}: {key}")

        for key in extra_keys:
            print(f"[warning] unused tag: {lang.upper()}: {key} (not defined in {ref_lang.upper()})")


def _load():
    """Tải ngôn ngữ hiện tại vào _STRINGS."""
    global _STRINGS, _LANG
    if not _LANG:
        _LANG = _DEFAULT_LANG
    _STRINGS = _load_language(_LANG)


def normalize_language(lang: str) -> str:
    """Chuẩn hóa mã ngôn ngữ (ví dụ: 'vi-VN' -> 'vi', 'JP' -> 'ja')."""
    if not lang:
        return _DEFAULT_LANG
    code = lang.strip().lower().replace('-', '_').split('_')[0]
    return 'ja' if code == 'jp' else code


def set_language(lang: str):
    """Chuyển đổi ngôn ngữ hoạt động."""
    global _LANG, _STRINGS

    lang = normalize_language(lang)
    _load_language(lang)

    _LANG = lang
    _STRINGS = _LANG_CACHE.get(lang, {})


def set_debug(enabled: bool):
    global _DEBUG_LANG
    _DEBUG_LANG = enabled


def set_warning(enabled: bool):
    global _WARN_I18N
    _WARN_I18N = enabled


def get_language() -> str:
    """Trả về mã ngôn ngữ hiện tại."""
    return _LANG or _DEFAULT_LANG


def has_key(key: str) -> bool:
    """Kiểm tra key có tồn tại (ngôn ngữ hiện tại hoặc mặc định) mà không in warning.

    Dùng cho các key động (ví dụ f"waifu_threshold_{category}") khi chưa chắc
    key đó đã được dịch hay chưa.
    """
    if not _STRINGS:
        _load()
    if key in _STRINGS:
        return True
    if _LANG and _LANG != _DEFAULT_LANG:
        return key in _load_language(_DEFAULT_LANG)
    return False


def tr(key: str, **kwargs) -> str:
    """Trả về chuỗi dịch theo key chỉ định."""
    if _DEBUG_LANG:
        return key

    if not _STRINGS:
        _load()

    # 1. Tìm key trong ngôn ngữ hiện tại
    text = _STRINGS.get(key)

    # 2. Nếu không thấy, fallback về ngôn ngữ mặc định
    if text is None and _LANG != _DEFAULT_LANG:
        if _WARN_I18N:
            print(f"[warning] missing key at {_get_call_location()}: language={_LANG}, key={key!r}")
        text = _load_language(_DEFAULT_LANG).get(key)

    # 3. Trả về chính key nếu cả hai nơi đều không có
    if text is None:
        if _WARN_I18N:
            print(f"[warning] missing key at {_get_call_location()}: key={key!r} missing from default language ({_DEFAULT_LANG})")
        text = key

    # Format các tham số động nếu có
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            if _WARN_I18N:
                print(f"[warning] invalid format tags at {_get_call_location()}: key={key!r}")

    return text


# Khởi tạo mặc định ban đầu
_load()
