"""
tagger_logic.py – WD14 Tagger backend for TKtagger

Supports:
  - Loading model from HuggingFace Hub (repo_id) OR local .onnx file
  - PNG alpha → white background flattening in /tmp before inference
  - Output as  tag_<stem><ext>  or overwrite existing caption file
  - Subfolder recursion from root_folder
  - Progress callback  cb(current, total, message)  for UI integration

Usage (standalone / test):
    from tagger_logic import run_tagger
    run_tagger(config, progress_cb=print)

Usage (from main_window slot):
    def _on_tagging_started(self, config):
        from tagger_logic import run_tagger
        from threading import Thread
        Thread(target=run_tagger, args=(config, self._tagger_progress), daemon=True).start()
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PIL import Image

from libs.file_formats import SUPPORTED_FORMATS, normalize_caption_extension
from libs.tagger_images import _collect_images

# ──────────────────────────────────────────────────────────────
#  Optional heavy imports – only needed at inference time
# ──────────────────────────────────────────────────────────────
try:
    import onnxruntime as ort

    print(f"Available providers: {ort.get_available_providers()}")
    _HAS_ORT = True
except ImportError:
    _HAS_ORT = False


# ──────────────────────────────────────────────────────────────
#  Constants
# ──────────────────────────────────────────────────────────────
IMAGE_EXTENSIONS: set[str] = set(SUPPORTED_FORMATS)
MODEL_FILENAME = "model.onnx"
TAGS_FILENAME = "selected_tags.csv"
MODEL_INPUT_SIZE = 448  # WD14 standard input resolution

RATING_TAGS = {
    "general": "rating:general",
    "sensitive": "rating:sensitive",
    "questionable": "rating:questionable",
    "explicit": "rating:explicit",
}

# ──────────────────────────────────────────────────────────────
#  Supported Architectures
# ──────────────────────────────────────────────────────────────
SUPPORTED_ARCHITECTURES: dict[str, str] = {
    "wd14": "WD14",
    "pixai": "PixAI",
    "camie_v2": "Camie Tagger V2",
    "dbv4_convnextv2": "DBV4 ConvNeXt V2 (Huge)",
}


def get_supported_architectures() -> dict[str, str]:
    """Trả về danh sách các kiến trúc Tagger được tagger_logic hỗ trợ."""
    return dict(SUPPORTED_ARCHITECTURES)


# ──────────────────────────────────────────────────────────────
#  Threshold categories (dynamic sliders)
# ──────────────────────────────────────────────────────────────
# Category ID → name. IDs: 0,1,3,4,5,6,9.
# NOTE: ID 6 = "year" comes from the project TODO and is NOT verified against
# every vocabulary file – check the model's tag mapping. Unknown IDs are kept as
# "category_<id>" so they still get a slider instead of being dropped.
CATEGORY_ID_NAMES: dict[int, str] = {
    0: "general",
    1: "artist",
    3: "copyright",
    4: "character",
    5: "meta",
    6: "year",
    9: "rating",
}
# Per-architecture ID overrides (PixAI uses ID 1 as "style", as before).
ARCH_CATEGORY_ID_OVERRIDES: dict[str, dict[int, str]] = {
    "pixai": {1: "style"},
}
CATEGORY_ALIASES: dict[str, str] = {
    "characters": "character",
    "copyrights": "copyright",
    "series": "copyright",
    "artists": "artist",
    "ratings": "rating",
    "metadata": "meta",
    "years": "year",
}
CATEGORY_ORDER: list[str] = [
    "general",
    "artist",
    "style",
    "copyright",
    "character",
    "meta",
    "year",
    "rating",
]

# Default thresholds (0-100) per architecture / category.
_FALLBACK_THRESHOLD: dict[str, int] = {
    "wd14": 35,
    "pixai": 25,
    "camie_v2": 55,
    "dbv4_convnextv2": 38,
}
_CATEGORY_DEFAULTS: dict[str, dict[str, int]] = {
    "wd14": {
        "general": 35,
        "character": 35,
        "artist": 35,
        "copyright": 35,
        "meta": 35,
        "rating": 0,  # 0 = always keep the top rating (old behaviour)
    },
    "pixai": {
        "general": 17,
        "style": 15,
        "copyright": 24,
        "character": 27,
        "meta": 17,
        "rating": 41,
    },
    "camie_v2": {
        "general": 55,
        "artist": 55,
        "copyright": 55,
        "character": 55,
        "meta": 55,
        "year": 55,
        "rating": 55,
    },
    "dbv4_convnextv2": {
        "general": 38,
        "character": 51,
        "rating": 0,
    },
}

# Static fallback used when no vocabulary can be read.
MODEL_THRESHOLD_CONFIGS: dict[str, dict[str, int]] = {
    "wd14": {"general": 35, "character": 35, "rating": 0},
    "pixai": {
        k: _CATEGORY_DEFAULTS["pixai"][k]
        for k in ("general", "style", "copyright", "character", "meta", "rating")
    },
    "camie_v2": {
        k: _CATEGORY_DEFAULTS["camie_v2"][k]
        for k in (
            "general",
            "artist",
            "copyright",
            "character",
            "meta",
            "year",
            "rating",
        )
    },
    "dbv4_convnextv2": {
        "general": 38,
        "character": 51,
        "rating": 0,
    },
}

_VOCAB_CATEGORY_CACHE: dict[tuple, frozenset] = {}


def _arch_key(architecture) -> str:
    key = str(architecture).lower() if architecture else "wd14"
    if key == "dbv4":
        key = "dbv4_convnextv2"
    return key if key in SUPPORTED_ARCHITECTURES else "wd14"


def _normalize_category(raw, architecture: str = "wd14") -> str:
    """Map a raw vocabulary category (ID or name) to a canonical category name."""
    text = str(raw).strip().lower()
    if re.fullmatch(r"-?\d+(\.0+)?", text):
        cid = int(float(text))
        override = ARCH_CATEGORY_ID_OVERRIDES.get(str(architecture).lower(), {})
        return override.get(cid) or CATEGORY_ID_NAMES.get(cid, f"category_{cid}")
    text = text.replace(" ", "_")
    return CATEGORY_ALIASES.get(text, text)


def _order_categories(categories) -> list[str]:
    def sort_key(name: str):
        idx = (
            CATEGORY_ORDER.index(name)
            if name in CATEGORY_ORDER
            else len(CATEGORY_ORDER)
        )
        return (idx, name)

    return sorted(set(categories), key=sort_key)


def _default_threshold(architecture: str, category: str) -> int:
    arch = _arch_key(architecture)
    return _CATEGORY_DEFAULTS[arch].get(category, _FALLBACK_THRESHOLD[arch])


def _normalize_threshold(value) -> float:
    """Accept 0-100 (UI) or 0.0-1.0 (backend) and return 0.0-1.0."""
    value = float(value)
    return value / 100.0 if value > 1.0 else value


def _find_vocabulary(model_path: Optional[str]) -> Optional[str]:
    if not model_path:
        return None
    model_dir = os.path.dirname(str(model_path))
    for name in (TAGS_FILENAME, "model_vocabulary.json"):
        candidate = os.path.join(model_dir, name)
        if os.path.isfile(candidate):
            return candidate
    return None


def _vocabulary_categories(vocabulary_path: str, architecture: str) -> frozenset:
    try:
        mtime = os.path.getmtime(vocabulary_path)
    except OSError:
        return frozenset()
    cache_key = (os.path.realpath(vocabulary_path), mtime, _arch_key(architecture))
    cached = _VOCAB_CATEGORY_CACHE.get(cache_key)
    if cached is not None:
        return cached
    rows = _load_tags_file(vocabulary_path)
    found = frozenset(
        _normalize_category(r.get("category", "general"), architecture) for r in rows
    )
    _VOCAB_CATEGORY_CACHE[cache_key] = found
    return found


def get_model_threshold_config(
    architecture,
    model_path: Optional[str] = None,
    vocabulary_path: Optional[str] = None,
) -> dict:
    """
    Single API for the UI: which threshold sliders does this model need?

    Returns {"architecture", "model_name", "categories": {name: default 0-100}}.
    Categories are read from the model's vocabulary when available; otherwise
    the static per-architecture list is used.
    """
    arch = _arch_key(architecture)
    vocab = (
        vocabulary_path if vocabulary_path and os.path.isfile(vocabulary_path) else None
    )
    vocab = vocab or _find_vocabulary(model_path)

    found: set[str] = set()
    if vocab:
        try:
            found = set(_vocabulary_categories(vocab, arch))
        except Exception:
            found = set()

    if found:
        # Every category found in the vocabulary gets a row (slider + use/last
        # toggles). Rating defaults to threshold 0 = always keep the top rating.
        names = _order_categories(found)
    else:
        names = list(MODEL_THRESHOLD_CONFIGS[arch].keys())

    model_name = ""
    if model_path:
        model_name = os.path.basename(
            os.path.dirname(str(model_path))
        ) or os.path.basename(str(model_path))
    return {
        "architecture": arch,
        "model_name": model_name,
        "categories": {c: _default_threshold(arch, c) for c in names},
    }


def get_architecture_thresholds(arch_id: str) -> dict[str, int]:
    """Kept for backward compatibility: static slider list by architecture."""
    return dict(MODEL_THRESHOLD_CONFIGS[_arch_key(arch_id)])


def _resolve_thresholds(config: dict) -> dict[str, float]:
    """Merge defaults → legacy gen/char thresholds → category_thresholds (all 0.0-1.0)."""
    arch = _arch_key(config.get("architecture"))
    out = {k: v / 100.0 for k, v in MODEL_THRESHOLD_CONFIGS[arch].items()}
    if config.get("gen_threshold") is not None:
        out["general"] = _normalize_threshold(config["gen_threshold"])
    if config.get("char_threshold") is not None:
        out["character"] = _normalize_threshold(config["char_threshold"])
    for key, value in (config.get("category_thresholds") or {}).items():
        out[_normalize_category(key, arch)] = _normalize_threshold(value)
    return out


def _category_flags(
    config: dict, category: str, default_use_rating: bool = False
) -> tuple[bool, bool]:
    """
    Return (use, as_last) for one category.

    config["category_use"][cat]  -> include this category's tags at all
    config["category_last"][cat] -> force this category's tags to the end
    Missing entries fall back to the legacy behaviour (use_rating / rating_as_last
    for "rating", use_quality for "quality", otherwise use=True, last=False).
    """
    arch = _arch_key(config.get("architecture"))
    use_map = {
        _normalize_category(k, arch): bool(v)
        for k, v in (config.get("category_use") or {}).items()
    }
    last_map = {
        _normalize_category(k, arch): bool(v)
        for k, v in (config.get("category_last") or {}).items()
    }
    use = use_map.get(category)
    if use is None:
        if category == "rating":
            use = bool(config.get("use_rating", default_use_rating))
        elif category == "quality":
            use = bool(config.get("use_quality", True))
        else:
            use = True
    last = last_map.get(category)
    if last is None:
        last = (
            bool(config.get("rating_as_last", False)) if category == "rating" else False
        )
    return use, last


def _needs_sigmoid(raw: np.ndarray, config: dict) -> bool:
    """Logits need sigmoid; models that already output probabilities must not get it twice."""
    forced = config.get("apply_sigmoid")
    if forced is not None:
        return bool(forced)
    return not (float(raw.min()) >= -1e-3 and float(raw.max()) <= 1.0 + 1e-3)


# ──────────────────────────────────────────────────────────────
#  Public entry point
# ──────────────────────────────────────────────────────────────


def run_tagger(
    config: dict,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> list[dict]:
    """
    Run WD14 tagging according to *config* (produced by WaifuTaggerWindow).

    Parameters
    ----------
    config       : dict from WaifuTaggerWindow.tagging_started signal
    progress_cb  : optional callable(current, total, message)

    Returns
    -------
    List of dicts: [{"path": str, "tags": [str], "skipped": bool, "error": str|None}]
    """
    _cb = progress_cb or (lambda *_: None)

    # 1. Validate dependencies
    if not _HAS_ORT:
        raise ImportError(
            "onnxruntime is not installed.\n"
            "Install it with:  pip install onnxruntime  (or onnxruntime-gpu)"
        )

    # 2. Resolve model & tags CSV
    _cb(0, 0, "Loading model…")
    onnx_path, csv_path = _resolve_model(config)

    # 3. Load tags list
    tags_df = _load_tags_file(csv_path)  # list of dicts: name, category
    rating_idxs, general_idxs, char_idxs = _split_tag_indices(tags_df)

    # 4. Load ONNX session
    session = _load_session(onnx_path)
    input_meta = session.get_inputs()[0]
    input_name = input_meta.name
    architecture = str(config.get("architecture", "wd14")).lower()
    if architecture == "camie_v2":
        expected_shape = [1, 3, 384, 384]
        actual_shape = input_meta.shape
        for axis, expected in enumerate(expected_shape):
            actual = actual_shape[axis] if axis < len(actual_shape) else None
            if isinstance(actual, int) and actual != expected:
                raise ValueError(
                    f"Selected architecture is camie_v2, but ONNX input shape is "
                    f"{actual_shape}; expected [batch, 3, 384, 384]. "
                    "Choose the matching Camie V2 model.onnx and vocabulary."
                )
    elif architecture == "dbv4_convnextv2":
        expected_shape = [1, 3, 512, 512]
        actual_shape = input_meta.shape
        for axis, expected in enumerate(expected_shape):
            actual = actual_shape[axis] if axis < len(actual_shape) else None
            if isinstance(actual, int) and actual != expected:
                raise ValueError(
                    f"Selected architecture is dbv4_convnextv2, but ONNX input shape is "
                    f"{actual_shape}; expected [1, 3, 512, 512]."
                )

    # 5. Collect image paths
    image_paths = _collect_images(config)
    total = len(image_paths)
    if total == 0:
        _cb(0, 0, "No images found.")
        return []

    _log_run_header(config, onnx_path, csv_path, tags_df, total)
    run_started = time.perf_counter()

    # 6. Prepare /tmp scratch dir — mọi ảnh cần tag đều được copy vào đây
    #    trước khi đưa cho ONNX xử lý. File gốc (.txt lẫn ảnh) KHÔNG bị đụng
    #    tới trong suốt quá trình chạy tagger; kết quả chỉ tồn tại trong
    #    temp + RAM cho tới khi người dùng bấm Save.
    tmp_dir = Path(tempfile.mkdtemp(prefix="tktagger_"))

    results = []
    try:
        for idx, img_path in enumerate(image_paths):
            img_path = Path(img_path)
            _cb(idx, total, f"[{idx + 1}/{total}] {img_path.name}")
            img_started = time.perf_counter()

            try:
                out_path = _caption_path(
                    img_path, config
                )  # đường dẫn .txt gốc (chỉ để đọc, không ghi)
                write_mode = config.get("write_mode", "overwrite")

                # Bỏ qua nếu cấu hình "skip" và file caption gốc đã tồn tại/có nội dung
                if write_mode == "skip" and out_path.exists():
                    existing_text = out_path.read_text(encoding="utf-8").strip()
                    if existing_text:
                        _log(
                            f"[{idx + 1}/{total}] {img_path.name} -> "
                            "skipped (caption already exists)"
                        )
                        # Đánh dấu skip để UI không load lại tốn RAM
                        results.append(
                            {
                                "path": str(img_path),
                                "tags": [
                                    t.strip()
                                    for t in existing_text.split(",")
                                    if t.strip()
                                ],
                                "skipped": True,
                                "error": None,
                            }
                        )
                        continue

                # 6a. Copy ảnh (không copy .txt) vào temp folder trước khi xử lý
                prepared = config.get("_prepared_images", {}).get(str(img_path))
                preparation_error = config.get("_image_errors", {}).get(str(img_path))
                if preparation_error:
                    raise ValueError(preparation_error)
                source = Path(prepared) if prepared else img_path
                tmp_img_path = tmp_dir / source.name
                shutil.copy2(source, tmp_img_path)

                # 6b. Flatten alpha nếu cần — thao tác luôn trên bản copy trong temp
                work_path = (
                    _flatten_alpha(tmp_img_path, tmp_dir)
                    if config.get("alpha_to_white")
                    else tmp_img_path
                )

                # 6c. Preprocess → numpy
                img_tensor = _preprocess_image(
                    work_path, config.get("architecture", "wd14")
                )

                # 6d. Run inference (ONNX chỉ "nhìn thấy" ảnh trong temp folder)
                raw_output = session.run(None, {input_name: img_tensor})[0][0]
                # Camie V2 may export logits or (mobile) probabilities; auto-detected.
                if str(config.get("architecture", "wd14")).lower() == "camie_v2":
                    raw_output = np.asarray(raw_output, dtype=np.float32)
                    if _needs_sigmoid(raw_output, config):
                        probs = 1.0 / (1.0 + np.exp(-np.clip(raw_output, -80.0, 80.0)))
                    else:  # already probabilities (e.g. mobile export) – no 2nd sigmoid
                        probs = raw_output
                else:
                    probs = raw_output

                if len(probs) != len(tags_df):
                    raise ValueError(
                        f"Model/vocabulary mismatch: model returned {len(probs)} scores, "
                        f"but vocabulary contains {len(tags_df)} tags. Check that model.onnx "
                        f"and model_vocabulary.json come from the same Camie V2 release."
                    )

                # 6e. Decode tags
                if str(config.get("architecture", "wd14")).lower() == "camie_v2":
                    tags = _decode_camie_tags(probs, tags_df, config)
                else:
                    tags = _decode_tags(
                        probs=probs,
                        tags_df=tags_df,
                        rating_idxs=rating_idxs,
                        general_idxs=general_idxs,
                        char_idxs=char_idxs,
                        config=config,
                    )

                _log(
                    f"[{idx + 1}/{total}] {img_path.name} -> {len(tags)} tags "
                    f"({time.perf_counter() - img_started:.2f}s)"
                )
                # 6f. Ghi cặp .txt MỚI vào temp folder (không ghi vào folder thật).
                #     Khi bật append_tags, merge dựa trên nội dung .txt GỐC
                #     hiện có (out_path) vì temp chưa từng có caption nào.
                tmp_caption_path = tmp_dir / out_path.name
                final_tags = _write_caption(
                    tmp_caption_path, tags, config, merge_source=out_path
                )

                # 6g. Đợi & xác nhận nội dung đã thực sự đổi trong temp folder,
                #     rồi trích xuất lại thành cặp .txt mới từ đó.
                final_tags = _read_back_tags_when_ready(tmp_caption_path, final_tags)

                # 6h. Kết quả (path ảnh GỐC + tags mới) được trả về cho caller.
                #     main_window sẽ lưu vào self.images[...] (RAM) và
                #     push một HistoryEntry mới; Undo/Redo chỉ thao tác trên
                #     RAM, file .txt gốc chỉ bị ghi khi người dùng bấm Save.
                results.append(
                    {
                        "path": str(img_path),
                        "tags": final_tags,
                        "skipped": False,
                        "error": None,
                    }
                )

            except Exception as exc:
                _log(f"[{idx + 1}/{total}] {img_path.name} -> ERROR: {exc}")
                results.append(
                    {
                        "path": str(img_path),
                        "tags": [],
                        "skipped": True,
                        "error": str(exc),
                    }
                )

    finally:
        # Dọn sạch toàn bộ temp scratch (ảnh copy + .txt tạm) sau khi xong batch
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

    _log_summary(results, tags_df, config, time.perf_counter() - run_started)
    _cb(total, total, f"Done – {total} images processed.")
    return results


# ──────────────────────────────────────────────────────────────
#  Run logging (printed to stdout)
# ──────────────────────────────────────────────────────────────


def _log(msg: str = "") -> None:
    print(msg, flush=True)


def _log_run_header(
    config: dict, onnx_path: str, csv_path: str, tags_df: list[dict], total: int
) -> None:
    arch = _arch_key(config.get("architecture"))
    thresholds = _resolve_thresholds(config)
    on_off = lambda v: "on" if v else "off"  # noqa: E731

    _log("=" * 64)
    _log("WD14 tagging started")
    _log("=" * 64)
    _log(f"  architecture : {arch}")
    _log(f"  model        : {onnx_path}")
    _log(f"  vocabulary   : {csv_path} ({len(tags_df)} tags)")
    _log(f"  images       : {total}")
    _log(f"  write mode   : {config.get('write_mode', 'overwrite')}")
    _log(
        "  options      : "
        f"alpha_to_white={on_off(config.get('alpha_to_white'))}, "
        f"remove_underscore={on_off(config.get('remove_underscore', True))}, "
        f"char_expand={on_off(config.get('char_expand', False))}, "
        f"append_tags={on_off(config.get('append_tags', False))}"
    )
    _log(
        f"  filters      : {len(config.get('prefix_tags') or [])} prefix tag(s), "
        f"{len(config.get('undesired_tags') or [])} undesired tag(s)"
    )
    _log("  categories   :")
    for cat in _order_categories(thresholds):
        use, last = _category_flags(
            config, cat, default_use_rating=(arch == "camie_v2")
        )
        _log(
            f"    {cat:<12} threshold={thresholds[cat]:.2f}  "
            f"use={'yes' if use else 'no ':<3}  last={'yes' if last else 'no'}"
        )
    _log("-" * 64)


def _log_summary(
    results: list[dict], tags_df: list[dict], config: dict, elapsed: float
) -> None:
    from collections import Counter

    arch = _arch_key(config.get("architecture"))
    remove_us = bool(config.get("remove_underscore", True))

    # tag text -> category (best effort: prefix / replaced / expanded tags → "other")
    cat_lookup: dict[str, str] = {}
    for row in tags_df:
        category = _normalize_category(row.get("category", "general"), arch)
        cat_lookup.setdefault(_clean_tag(str(row["name"]), remove_us), category)
    for rating_tag in RATING_TAGS.values():
        cat_lookup[rating_tag] = "rating"

    tagged = [r for r in results if not r.get("skipped") and not r.get("error")]
    kept = [r for r in results if r.get("skipped") and not r.get("error")]
    failed = [r for r in results if r.get("error")]

    freq: Counter = Counter(t for r in tagged for t in r["tags"])
    per_cat_total: Counter = Counter()
    per_cat_unique: Counter = Counter()
    for tag, n in freq.items():
        category = cat_lookup.get(tag, "other")
        per_cat_total[category] += n
        per_cat_unique[category] += 1

    counts = [len(r["tags"]) for r in tagged]
    total_tags = sum(counts)

    _log("=" * 64)
    _log("WD14 tagging finished")
    _log("=" * 64)
    _log(f"  images total          : {len(results)}")
    _log(f"  tagged                : {len(tagged)}")
    _log(f"  skipped (had caption) : {len(kept)}")
    _log(f"  failed                : {len(failed)}")
    _log(
        f"  time                  : {elapsed:.1f}s",
    )
    if elapsed > 0 and tagged:
        _log(f"  speed                 : {len(tagged) / elapsed:.2f} img/s")
    if counts:
        _log(f"  tags generated        : {total_tags}")
        _log(f"  unique tags           : {len(freq)}")
        _log(
            f"  tags per image        : avg {total_tags / len(counts):.1f} "
            f"| min {min(counts)} | max {max(counts)}"
        )
        _log("  by category (total / unique):")
        for category in sorted(per_cat_total, key=lambda c: (-per_cat_total[c], c)):
            label = (
                "other (prefix/replaced/expanded)" if category == "other" else category
            )
            _log(
                f"    {label:<12} {per_cat_total[category]:>7} / {per_cat_unique[category]}"
            )
        _log("  top 10 tags:")
        for tag, n in freq.most_common(10):
            _log(f"    {n:>6}  {tag}")
    if failed:
        _log("  errors:")
        for r in failed[:10]:
            _log(f"    {os.path.basename(r['path'])}: {r['error']}")
        if len(failed) > 10:
            _log(f"    ... and {len(failed) - 10} more")
    _log("=" * 64)


# ──────────────────────────────────────────────────────────────
#  Model resolution
# ──────────────────────────────────────────────────────────────


def _resolve_model(config: dict) -> tuple[str, str]:
    """Return (onnx_path, tags_path) from local or bundled files only."""
    local_onnx = config.get("onnx_path")
    local_tags = config.get("csv_path") or config.get("tags_path")

    if local_onnx and os.path.isfile(local_onnx):
        if local_tags and os.path.isfile(local_tags):
            return local_onnx, local_tags

        model_dir = os.path.dirname(local_onnx)
        candidates = (
            os.path.join(model_dir, "selected_tags.csv"),
            os.path.join(model_dir, "model_vocabulary.json"),
        )
        for sibling in candidates:
            if os.path.isfile(sibling):
                return local_onnx, sibling

        raise FileNotFoundError(
            "ONNX model found, but tags file was not found.\n"
            f"Checked: {', '.join(candidates)}\n"
            "Please select a tags file in Settings."
        )

    try:
        from libs.app_paths import bundled_model

        bundled = bundled_model(config.get("repo_id"))
    except ImportError:
        bundled = None

    if bundled:
        return bundled

    raise FileNotFoundError(
        "No valid local ONNX model found.\n"
        "Please download a model by Repo ID in Settings or select a local model file."
    )


# ──────────────────────────────────────────────────────────────
#  Tags Loader (Supported CSV and JSON)
# ──────────────────────────────────────────────────────────────


def _load_tags_file(tags_path: str) -> list[dict]:
    """Load WD14 CSV or CL/Camie JSON vocabulary into ordered {name, category} rows."""
    tags_path = Path(tags_path)
    if not tags_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file từ vựng: {tags_path}")

    if tags_path.suffix.lower() == ".json":
        import json

        with open(tags_path, encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            rows = []
            for item in data:
                if isinstance(item, dict):
                    name = (
                        item.get("name") or item.get("tag") or item.get("label") or ""
                    )
                    category = item.get("category", "general")
                else:
                    name, category = str(item), "general"
                if name:
                    rows.append({"name": str(name), "category": category})
            return rows

        if not isinstance(data, dict):
            raise ValueError("Vocabulary JSON must be a list or object.")

        # Camie/CL Tagger V2 format: idx_to_tag + tag_to_category + categories.
        idx_to_tag = data.get("idx_to_tag")
        if isinstance(idx_to_tag, dict):
            tag_to_category = data.get("tag_to_category", {}) or {}
            categories = data.get("categories", {}) or {}
            if isinstance(categories, list):
                categories = {str(i): value for i, value in enumerate(categories)}
            rows = []
            try:
                ordered = sorted(idx_to_tag.items(), key=lambda item: int(item[0]))
            except (TypeError, ValueError):
                ordered = list(idx_to_tag.items())
            for index, name in ordered:
                index_s, name = str(index), str(name)
                raw_cat = tag_to_category.get(
                    index_s, tag_to_category.get(name, "general")
                )
                if isinstance(raw_cat, (int, float)) or str(raw_cat).isdigit():
                    raw_cat = categories.get(str(int(raw_cat)), raw_cat)
                if isinstance(raw_cat, dict):
                    raw_cat = raw_cat.get("name", raw_cat.get("label", "general"))
                rows.append({"name": name, "category": str(raw_cat).lower()})
            if not rows:
                raise ValueError("Camie vocabulary idx_to_tag is empty.")
            return rows

        # Other JSON variants supported by older CL Tagger exports.
        tag_list = data.get("tags") or data.get("vocabulary") or data.get("labels")
        if isinstance(tag_list, list):
            rows = []
            for item in tag_list:
                if isinstance(item, dict):
                    name = (
                        item.get("name") or item.get("tag") or item.get("label") or ""
                    )
                    category = item.get("category", "general")
                else:
                    name, category = str(item), "general"
                if name:
                    rows.append({"name": str(name), "category": category})
            return rows

        raise ValueError(
            "JSON vocabulary format not recognized. Expected idx_to_tag (Camie V2), "
            "or tags/vocabulary/labels list."
        )

    rows = []
    with open(tags_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = row.get("name") or row.get("tag") or ""
            category = row.get("category", 0)
            if name:
                try:
                    category = int(category)
                except (TypeError, ValueError):
                    pass
                rows.append({"name": name, "category": category})
    return rows


def _split_tag_indices(tags_df: list[dict]) -> tuple[list[int], list[int], list[int]]:
    """Return (rating, general, character) index lists using normalized categories."""
    names = [_normalize_category(t.get("category", -1)) for t in tags_df]
    rating_idxs = [i for i, c in enumerate(names) if c == "rating"]
    general_idxs = [i for i, c in enumerate(names) if c == "general"]
    char_idxs = [i for i, c in enumerate(names) if c == "character"]
    return rating_idxs, general_idxs, char_idxs


# ──────────────────────────────────────────────────────────────
#  ONNX session
# ──────────────────────────────────────────────────────────────


def _load_session(onnx_path: str) -> "ort.InferenceSession":
    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    try:
        return ort.InferenceSession(onnx_path, providers=providers)
    except Exception:
        # Fallback to CPU only
        return ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])


# ──────────────────────────────────────────────────────────────
#  Image pre-processing
# ──────────────────────────────────────────────────────────────


def _flatten_alpha(src: Path, tmp_dir: Path) -> Path:
    """
    If *src* has an alpha channel, composite it over white and save
    a JPEG/PNG to *tmp_dir*.  Returns the work path.
    If no alpha, returns *src* unchanged.
    """
    with Image.open(src) as img:
        if img.mode not in ("RGBA", "LA") and not (
            img.mode == "P" and "transparency" in img.info
        ):
            return src  # no alpha, nothing to do

        # Convert to RGBA to handle palette transparency
        img = img.convert("RGBA")
        background = Image.new("RGBA", img.size, (255, 255, 255, 255))
        background.paste(img, mask=img.split()[3])  # alpha as mask
        flat = background.convert("RGB")

        dest = tmp_dir / (src.stem + "_flat.png")
        flat.save(dest, format="PNG")
        return dest


def _preprocess_image(path: Path, architecture: str = "wd14") -> np.ndarray:
    """Preprocess image for the selected ONNX architecture."""
    architecture = str(architecture or "wd14").lower()
    with Image.open(path) as img:
        img = img.convert("RGB")

        if architecture == "camie_v2":
            # Camie V2 / SigLIP2: direct 384x384 RGB resize, [0,1] -> [-1,1], NCHW.
            img = img.resize((384, 384), Image.Resampling.BICUBIC)
            arr = np.asarray(img, dtype=np.float32) / 255.0
            arr = (arr - 0.5) / 0.5
            return np.transpose(arr, (2, 0, 1))[None, ...].astype(np.float32)

        if architecture == "pixai":
            size = 1008
            scale = size / max(img.size)
            width, height = round(img.width * scale), round(img.height * scale)
            img = img.resize((width, height), Image.Resampling.BICUBIC)
            canvas = Image.new("RGB", (size, size), (0, 0, 0))
            canvas.paste(img, ((size - width) // 2, (size - height) // 2))
            arr = np.asarray(canvas, dtype=np.float32) / 255.0
            arr = (arr - 0.5) / 0.5
            return np.transpose(arr, (2, 0, 1))[None, ...]

        if architecture in ("dbv4_convnextv2", "dbv4"):
            # 1. Pad image to square with white background (255, 255, 255)
            img = _pad_to_square(img, fill=255)
            # 2. Resize 512x512 with Bicubic interpolation
            img = img.resize((512, 512), Image.Resampling.BICUBIC)
            # 3. Float32 array in range [0.0, 1.0]
            arr = np.asarray(img, dtype=np.float32) / 255.0
            # 4. Normalize using standard ImageNet mean & std
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            arr = (arr - mean) / std
            # 5. HWC -> NCHW: [512, 512, 3] -> [1, 3, 512, 512]
            return np.transpose(arr, (2, 0, 1))[None, ...].astype(np.float32)

        # WD14: square padding, 448px, BGR, NHWC.
        img = _pad_to_square(img)
        img = img.resize((MODEL_INPUT_SIZE, MODEL_INPUT_SIZE), Image.Resampling.BICUBIC)
        arr = np.asarray(img, dtype=np.float32)[:, :, ::-1]
        return np.expand_dims(arr, axis=0)


def _pad_to_square(img: Image.Image, fill: int = 255) -> Image.Image:
    w, h = img.size
    if w == h:
        return img
    size = max(w, h)
    canvas = Image.new("RGB", (size, size), (fill, fill, fill))
    canvas.paste(img, ((size - w) // 2, (size - h) // 2))
    return canvas


# ──────────────────────────────────────────────────────────────
#  Tag decoding
# ──────────────────────────────────────────────────────────────


def _decode_camie_tags(
    probs: np.ndarray,
    tags_df: list[dict],
    config: dict,
) -> list[str]:
    """Decode Camie V2 probabilities with one threshold per category."""
    thresholds = _resolve_thresholds(config)
    fallback = _normalize_threshold(config.get("camie_threshold", 0.55))
    remove_us = bool(config.get("remove_underscore", True))
    undesired = set(config.get("undesired_tags", []))
    prefix_tags = list(config.get("prefix_tags", []))
    rep_map = config.get("replacement_map", {}) or {}

    flags: dict[str, tuple[bool, bool]] = {}
    selected: list[tuple[str, str]] = []  # (category, tag) in vocabulary order
    for i, item in enumerate(tags_df):
        category = _normalize_category(item.get("category", "general"), "camie_v2")
        if category not in flags:
            flags[category] = _category_flags(config, category, default_use_rating=True)
        if not flags[category][0]:  # "use this tag" is off
            continue
        if float(probs[i]) >= thresholds.get(category, fallback):
            name = _clean_tag(str(item["name"]), remove_us)
            selected.append((category, rep_map.get(name, name)))

    selected = [(c, t) for c, t in selected if t and t not in undesired]
    # "Force as last": those categories go to the end, in canonical category order.
    last_cats = _order_categories(c for c, (use, last) in flags.items() if use and last)
    selected = [t for c, t in selected if c not in last_cats] + [
        t for cat in last_cats for c, t in selected if c == cat
    ]
    seen = set()
    result = []
    for tag in prefix_tags:
        tag = str(tag).strip()
        if tag and tag not in seen and tag not in undesired:
            result.append(tag)
            seen.add(tag)
    for tag in selected:
        if tag not in seen:
            result.append(tag)
            seen.add(tag)
    return result


def _decode_tags(
    probs: np.ndarray,
    tags_df: list[dict],
    rating_idxs: list[int],
    general_idxs: list[int],
    char_idxs: list[int],
    config: dict,
) -> list[str]:
    arch = _arch_key(config.get("architecture"))
    thresholds = _resolve_thresholds(config)
    gen_thresh = thresholds.get("general", 0.35)
    char_thresh = thresholds.get("character", 0.35)
    remove_us = config.get("remove_underscore", True)
    char_expand = config.get("char_expand", False)
    undesired = set(config.get("undesired_tags", []))
    prefix_tags = list(config.get("prefix_tags", []))
    rep_map = config.get("replacement_map", {})

    # Per-category flags: (use this tag, force as last)
    flags: dict[str, tuple[bool, bool]] = {}

    def flag(category: str) -> tuple[bool, bool]:
        if category not in flags:
            flags[category] = _category_flags(config, category)
        return flags[category]

    # entries: (category, tag) in the default order
    entries: list[tuple[str, str]] = []

    # ── character tags ────────────────────────────
    if flag("character")[0]:
        for i in char_idxs:
            if probs[i] >= char_thresh:
                name = _clean_tag(tags_df[i]["name"], remove_us)
                if char_expand:
                    name = _expand_parens(name)
                entries.append(("character", name))

    # ── general tags ──────────────────────────────
    if flag("general")[0]:
        for i in general_idxs:
            if probs[i] >= gen_thresh:
                entries.append(("general", _clean_tag(tags_df[i]["name"], remove_us)))

    # ── other categories (artist, style, copyright, meta, year, ...) ──
    # Only categories that have a threshold (UI slider or architecture default).
    handled = {"general", "character", "rating"}
    for index, tag in enumerate(tags_df):
        category = _normalize_category(tag.get("category"), arch)
        if category in handled or category not in thresholds:
            continue
        if not flag(category)[0]:
            continue
        if probs[index] >= thresholds[category]:
            entries.append((category, _clean_tag(tag["name"], remove_us)))

    # ── rating tag ────────────────────────────────
    rating_use, rating_last = flag("rating")
    rating_tag: list[str] = []
    if rating_use and rating_idxs:
        best_idx = max(rating_idxs, key=lambda i: probs[i])
        raw_name = tags_df[best_idx]["name"]
        if probs[best_idx] >= thresholds.get("rating", 0.0):
            rating_tag = [RATING_TAGS.get(raw_name, raw_name)]

    # ── assemble ──────────────────────────────────
    # Default: rating first, then character + general + others.
    # "Force as last" categories are moved to the end (canonical category order).
    head = rating_tag if (rating_use and not rating_last) else []

    last_cats = _order_categories(c for c, (use, last) in flags.items() if use and last)
    body = [t for c, t in entries if c not in last_cats]
    tail: list[str] = []
    for cat in last_cats:
        if cat == "rating":
            tail.extend(rating_tag)
        else:
            tail.extend(t for c, t in entries if c == cat)

    all_tags: list[str] = head + body + tail

    # Apply replacement map
    all_tags = [rep_map.get(t, t) for t in all_tags]

    # Remove undesired
    all_tags = [t for t in all_tags if t not in undesired]

    # Deduplicate while preserving order
    seen: set[str] = set()
    deduped: list[str] = []
    for t in all_tags:
        if t not in seen:
            seen.add(t)
            deduped.append(t)

    # Prepend prefix tags
    result: list[str] = []
    for p in prefix_tags:
        if p and p not in seen:
            result.append(p)
    result.extend(deduped)

    return result


def _clean_tag(name: str, remove_underscore: bool) -> str:
    if remove_underscore:
        name = name.replace("_", " ")
    return name.strip()


def _expand_parens(name: str) -> str:
    """
    Convert 'character_(series)' style to 'character, series'.
    e.g. 'hatsune_miku_(vocaloid)' → 'hatsune miku, vocaloid'
    """

    def repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        return f", {inner}"

    return re.sub(r"\(([^)]+)\)", repl, name).strip(", ")


# ──────────────────────────────────────────────────────────────
#  Caption file I/O
# ──────────────────────────────────────────────────────────────


def _caption_path(img_path: Path, config: dict) -> Path:
    ext = "." + normalize_caption_extension(config.get("ext", ".txt"))
    stem = img_path.stem
    filename = f"{stem}{ext}"

    return img_path.parent / filename


def _write_caption(
    out_path: Path,
    tags: list[str],
    config: dict,
    merge_source: Optional[Path] = None,
) -> list[str]:
    """Write caption file and return the final list of tags actually written.

    append_tags (the UI checkbox) or legacy write_mode="append" merges
    existing + new tags. Otherwise the result is `tags` as-is.
    The local pipeline handles write_mode="skip" before calling this helper.
    The return value lets callers keep in-memory tag state in sync with disk.

    merge_source : file to read the *existing* tags from when appending. Defaults to out_path itself (old behaviour). Used by the
        temp-folder workflow, where out_path lives in the scratch dir and has
        no prior content, so the merge base must come from the real .txt
        next to the original image instead.
    """
    normalize_caption_extension(out_path.suffix)
    sep = config.get("separator", ", ")
    write_mode = config.get("write_mode", "overwrite")
    source = merge_source if merge_source is not None else out_path

    append = bool(config.get("append_tags", False)) or write_mode == "append"
    if append and source.exists():
        existing_text = source.read_text(encoding="utf-8").strip()
        existing_tags = [t.strip() for t in existing_text.split(",") if t.strip()]
        # merge: keep existing, append new ones that aren't already there
        existing_set = set(existing_tags)
        merged = existing_tags + [t for t in tags if t not in existing_set]
        content = sep.join(merged)
        out_path.write_text(content, encoding="utf-8")
        return merged
    else:
        content = sep.join(tags)
        out_path.write_text(content, encoding="utf-8")
        return tags


def _read_back_tags_when_ready(
    caption_path: Path,
    expected_tags: list[str],
    timeout: float = 2.0,
    interval: float = 0.02,
) -> list[str]:
    """Chờ tới khi file caption trong temp folder thực sự đã ghi xong nội
    dung, rồi đọc lại và trích xuất thành list tag mới.

    Việc ghi file trong _write_caption() là đồng bộ nên trong đa số trường
    hợp file đã sẵn sàng ngay lập tức; vòng lặp này chỉ để đảm bảo an toàn
    trên các hệ thống file mạng/chậm trước khi trích xuất lại nội dung.
    """
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        # An empty caption is ready too when inference returned no tags.
        if caption_path.exists() and (
            not expected_tags or caption_path.stat().st_size > 0
        ):
            break
        time.sleep(interval)

    if not caption_path.exists():
        # Fallback: không đọc lại được từ temp, dùng thẳng giá trị đã tính
        return expected_tags

    text = caption_path.read_text(encoding="utf-8").strip()
    sep = ","  # tag list luôn phân tách bằng dấu phẩy dù separator hiển thị có khác
    return [t.strip() for t in text.split(sep) if t.strip()]


# ──────────────────────────────────────────────────────────────
#  Image collection
# ──────────────────────────────────────────────────────────────

# ──────────────────────────────────────────────────────────────
#  Convenience: check environment
# ──────────────────────────────────────────────────────────────


def check_dependencies() -> dict[str, bool]:
    """Return dict of required package availability for UI diagnostics."""
    return {
        "onnxruntime": _HAS_ORT,
        "PIL": True,  # always required; import would have failed already
        "numpy": True,
    }


# ──────────────────────────────────────────────────────────────
#  Quick CLI test
# ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import json
    import sys

    test_config = {
        "repo_id": "SmilingWolf/wd-v1-4-convnextv2-tagger-v2",
        "onnx_path": None,
        "csv_path": None,
        "force_download": False,
        "ext": ".txt",
        "separator": ", ",
        "tag_prefix_output": True,
        "alpha_to_white": True,
        "target_folder": sys.argv[1] if len(sys.argv) > 1 else ".",
        "root_folder": sys.argv[1] if len(sys.argv) > 1 else ".",
        "include_subfolders": False,
        "gen_threshold": 0.35,
        "char_threshold": 0.35,
        "char_expand": False,
        "remove_underscore": True,
        "append_tags": False,
        "use_rating": True,
        "rating_as_last": True,
        "prefix_tags": [],
        "undesired_tags": [],
        "replacement_map": {},
    }

    def progress(cur, total, msg):
        print(f"[{cur}/{total}] {msg}")

    results = run_tagger(test_config, progress_cb=progress)
    print(json.dumps(results, indent=2, ensure_ascii=False))
