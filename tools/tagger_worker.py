"""Entry point executed by an installed tool's Python, never by Qt."""

import json
import sys
from pathlib import Path


def main():
    # The host reads our output as UTF-8, but a piped child on Windows defaults to
    # the locale codepage (and -I ignores PYTHONIOENCODING), so file names or tags
    # with non-ASCII characters could crash print(). Force UTF-8 explicitly.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    # -I isolates the worker from the GUI environment; load only our backend.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))
    from external_tagger import PROGRESS_PREFIX
    from tagger_logic import run_tagger

    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))

    def progress(current, total, message):
        print(PROGRESS_PREFIX + json.dumps([current, total, message]), flush=True)

    result = run_tagger(config, progress)
    Path(sys.argv[2]).write_text(
        json.dumps(result, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
