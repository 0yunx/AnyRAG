"""Executable FastAPI entry point for the AnyRAG backend."""

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SRC_ROOT = _HERE.parent
_PROJECT_ROOT = _SRC_ROOT.parent
# Drop the script directory from sys.path so sibling subpackages do not
# shadow installed packages when this file is launched directly as a script.
_kept = []
for _entry in sys.path:
    try:
        _resolved = Path(_entry).resolve()
    except OSError:
        _resolved = None
    if _resolved != _HERE:
        _kept.append(_entry)
sys.path[:] = _kept
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
# Normalize cwd to the project root so relative paths in .env (model assets,
# SQLite, etc.) resolve the same as running uvicorn from the project root.
os.chdir(_PROJECT_ROOT)
# Bypass the system HTTP proxy for loopback so the local Qdrant client
# connects directly; a system proxy (e.g. 127.0.0.1:7890) otherwise returns 502.
_BYPASS = "127.0.0.1,localhost,::1"
for _var in ("NO_PROXY", "no_proxy"):
    _cur = [i for i in os.environ.get(_var, "").split(",") if i]
    _merged = []
    for _i in _cur + _BYPASS.split(","):
        if _i not in _merged:
            _merged.append(_i)
    os.environ[_var] = ",".join(_merged)

import uvicorn

from backend.api.app import create_app

app = create_app()


def main() -> None:
    """Start the local backend on its documented development address."""

    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
