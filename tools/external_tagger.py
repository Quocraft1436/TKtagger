"""Discover installed WD14 assets and run inference in their Python environment.

AI dependencies are loaded by the worker using the selected tool interpreter.
AVIF images are decoded lazily in the host to support older tool Pillow versions.
"""

import json
import os
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

TOOL_TYPES = {
    "kohya_ss": ("wd14_tagger_model", "models"),
    "comfyui": ("models/onnx_models", "models/taggers", "models"),
    "onetrainer": ("models",),
    "animagine": ("models",),
    "self": ("models",),
    "sd_scripts": ("wd14_tagger_model", "models"),
}
PROGRESS_PREFIX = "@@TKTAGGER@@"


def _echo_worker_line(line):
    """Forward a non-progress worker line (its print() output) to the host console."""
    stream = sys.stdout
    if stream is None:  # windowed/frozen app without a console
        return
    try:
        stream.write(line if line.endswith("\n") else line + "\n")
        stream.flush()
    except Exception:
        pass


def detect_tool_type(root):
    root = Path(root).expanduser()
    if (root / "kohya_gui").is_dir() or (root / "kohya_gui.py").is_file():
        return "kohya_ss"
    if (root / "finetune").is_dir() and (root / "library").is_dir():
        return "sd_scripts"
    if (root / "main.py").is_file() and (root / "comfy").is_dir():
        return "comfyui"
    raise ValueError("Cannot identify this tool. Choose its tool type manually.")


def discover_tool(tool_path, tool_type="auto"):
    if not str(tool_path).strip():
        raise ValueError("Select the installed tool folder first.")
    root = Path(tool_path).expanduser().absolute()
    if not root.is_dir():
        raise ValueError(f"Tool folder not found: {root}")
    kind = detect_tool_type(root) if tool_type == "auto" else tool_type
    if kind not in TOOL_TYPES:
        raise ValueError(f"Unsupported tool type: {kind}")
    interpreters = [
        root / name / suffix
        for name in (".venv", "venv", "env")
        for suffix in ("bin/python", "Scripts/python.exe")
    ]
    python = next(
        (p for p in interpreters if p.is_file() and os.access(p, os.X_OK)), None
    )
    models = []
    seen = set()
    for relative in TOOL_TYPES[kind]:
        model_root = root / relative
        if not model_root.is_dir():
            continue
        for onnx in sorted(model_root.rglob("*.onnx")):
            csv = onnx.with_name("selected_tags.csv")
            if csv.is_file() and onnx.resolve() not in seen:
                seen.add(onnx.resolve())
                models.append(
                    {
                        "name": onnx.parent.name,
                        "source": kind,
                        "architecture": "pixai"
                        if "pixai" in str(onnx).lower()
                        else "wd14",
                        "onnx_path": str(onnx),
                        "csv_path": str(csv),
                    }
                )
    return {
        "tool_path": str(root),
        "tool_type": kind,
        "python_path": str(python) if python else "",
        "models": models,
    }


def validate_external_config(config):
    tool_type = config.get("tool_type", "self")
    tool_path = config.get("tool_path") or str(Path(__file__).resolve().parent.parent)
    info = discover_tool(tool_path, tool_type)
    python_value = config.get("python_path") or info["python_path"] or sys.executable
    python = Path(python_value).expanduser()
    if not python.is_file() or not os.access(python, os.X_OK):
        raise ValueError("Selected Python interpreter is missing or not executable.")
    onnx = Path(config.get("onnx_path") or "").expanduser()
    csv = Path(config.get("csv_path") or "").expanduser()
    if not onnx.is_file() or not csv.is_file():
        raise ValueError("Select a model file and its tag CSV.")
    return info, python.absolute(), onnx.absolute(), csv.absolute()


def run_external_tagger(config, progress_cb=None):
    info, python, onnx, csv = validate_external_config(config)
    worker_config = dict(
        config, onnx_path=str(onnx), csv_path=str(csv), force_download=False
    )
    # Absolute paths survive the worker's tool-specific working directory.
    for key in ("target_folder", "root_folder"):
        if worker_config.get(key):
            worker_config[key] = str(Path(worker_config[key]).absolute())
    worker = Path(__file__).with_name("tagger_worker.py")
    with tempfile.TemporaryDirectory(prefix="tktagger-worker-") as directory:
        request = Path(directory) / "request.json"
        response = Path(directory) / "response.json"
        # Keep original dataset paths for captions/results. Only inference uses
        # PNG copies, decoded by the host's AVIF-capable Pillow installation.
        prepared, errors = _prepare_avif_images(
            worker_config, Path(directory), progress_cb
        )
        worker_config["_prepared_images"] = prepared
        worker_config["_image_errors"] = errors
        request.write_text(
            json.dumps(worker_config, ensure_ascii=False), encoding="utf-8"
        )
        env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        # Frozen Linux builds prepend their own libraries; external Python must
        # use the tool's native libraries instead of the bundle's copies.
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        elif getattr(sys, "frozen", False):
            env.pop("LD_LIBRARY_PATH", None)
        env["HF_HUB_OFFLINE"] = "1"
        env["VIRTUAL_ENV"] = str(python.parent.parent)
        env["PATH"] = str(python.parent) + os.pathsep + env.get("PATH", "")
        restore_dll_directory = None
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            import ctypes

            restore_dll_directory = getattr(sys, "_MEIPASS", None)
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            process = subprocess.Popen(
                [
                    str(python),
                    "-I",
                    "-B",
                    "-u",
                    str(worker),
                    str(request),
                    str(response),
                ],
                cwd=info["tool_path"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
            )
        finally:
            if restore_dll_directory is not None:
                ctypes.windll.kernel32.SetDllDirectoryW(restore_dll_directory)
        tail = deque(maxlen=30)
        try:
            for line in process.stdout:
                tail.append(line.rstrip())
                if line.startswith(PROGRESS_PREFIX):
                    message = json.loads(line[len(PROGRESS_PREFIX) :])
                    if progress_cb:
                        progress_cb(*message)
                else:
                    # Everything else is the worker's own log (tagger_logic prints).
                    _echo_worker_line(line)
            code = process.wait()
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if code or not response.is_file():
            raise RuntimeError(
                "Selected Python could not run the tagger. Check numpy, Pillow and onnxruntime in that environment.\n"
                + "\n".join(tail)
            )
        return json.loads(response.read_text(encoding="utf-8"))


def _prepare_avif_images(config, directory, progress_cb=None):
    from libs.tagger_images import _collect_images

    prepared, errors = {}, {}
    paths = [path for path in _collect_images(config) if path.suffix.lower() == ".avif"]
    for index, path in enumerate(paths):
        if progress_cb:
            progress_cb(index, len(paths), f"Decoding AVIF: {path.name}")
        try:
            from PIL import Image, ImageOps

            destination = directory / f"avif_{index}.png"
            with Image.open(path) as image:
                ImageOps.exif_transpose(image).convert("RGBA").save(
                    destination, format="PNG"
                )
            prepared[str(path)] = str(destination)
        except Exception as exc:
            errors[str(path)] = f"Cannot decode AVIF {path}: {exc}"
    return prepared, errors
